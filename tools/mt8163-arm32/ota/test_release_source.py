#!/usr/bin/env python3
"""Behavioral tests of OTA release transport selection (real shell, fake curl).

This fork publishes signed releases on GitHub Releases of
powdermilkman/LibreEcho and has no download domain, so by default the device
probes no mirror and asks GitHub directly. A mirror can still be configured
(RELEASE_MIRROR); then a healthy mirror is preferred and an unhealthy one falls
back to GitHub.
"""
from pathlib import Path
import os
import shutil
import subprocess
import tempfile
import unittest

INITRAMFS = Path(__file__).resolve().parents[1] / 'initramfs'
FETCHER = INITRAMFS / 'libreecho-update-fetch'
GENERATION = INITRAMFS / 'libreecho-generation'
BUSYBOX = shutil.which('busybox') or '/bin/busybox'
TAG = 'radar-puffin-build-' + 'a' * 7 + '-' + 'b' * 16 + '-' + 'c' * 16
SHA256 = 'd' * 64
GITHUB = 'https://github.com/powdermilkman/LibreEcho/releases'
MIRROR = 'https://dl.example.invalid'

# Records every requested URL. The health endpoint answers per $HEALTH; the dev
# pointer answers with a valid two-line pointer from either transport.
FAKE_CURL = r'''#!/bin/sh
out=; headers=; url=
while [ "$#" -gt 0 ]; do
  case "$1" in
    --output) out=$2; shift 2 ;;
    --dump-header) headers=$2; shift 2 ;;
    --stderr|--max-time|--connect-timeout|--max-filesize|--cacert|--proto|--proto-redir|--range|--write-out) shift 2 ;;
    -*) shift ;;
    *) url=$1; shift ;;
  esac
done
printf '%s\n' "$url" >> "$CURL_LOG"
case "$url" in
  */healthz)
    case "$HEALTH" in
      ok) body='libreecho-dl ok' ;;
      wrong) body='captive portal' ;;
      down) exit 7 ;;
      http500) printf 'HTTP/1.1 500 Error\r\n\r\n' > "$headers"; exit 22 ;;
    esac
    printf 'HTTP/1.1 200 OK\r\nContent-Length: %s\r\n\r\n' "$(( ${#body} + 1 ))" > "$headers"
    printf '%s\n' "$body" > "$out"; exit 0 ;;
  */download/radar-puffin-dev-channel/release-pointer-v3.txt)
    body=$(printf '%s\n%s\n' "$TEST_TAG" "$TEST_SHA")
    printf 'HTTP/1.1 200 OK\r\nContent-Length: %s\r\n\r\n' "$(printf '%s\n' "$body" | wc -c)" > "$headers"
    printf '%s\n' "$body" > "$out"; exit 0 ;;
esac
exit 22
'''


class ReleaseSourceSelectionTests(unittest.TestCase):
    def run_selection(self, health, channel='dev', mirror=''):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            curl = root / 'fake-curl'
            curl.write_text(FAKE_CURL)
            curl.chmod(0o755)
            update = root / 'data/libreecho/update'
            (update / 'incoming').mkdir(parents=True)
            (root / 'run/libreecho').mkdir(parents=True)
            (root / 'target').write_text('target_id=radar_puffin\n')
            source = FETCHER.read_text()
            source = source[:source.rfind('case "${1:-}" in')]
            source = source.replace('ROOT=/data/libreecho/update', 'ROOT=' + str(update))
            source = source.replace('CURL_STDERR=/run/libreecho/ota-curl.stderr',
                                    'CURL_STDERR=' + str(update / 'curl.stderr'))
            source = source.replace('CURL_HEADERS=/run/libreecho/ota-curl.headers',
                                    'CURL_HEADERS=' + str(update / 'curl.headers'))
            source = source.replace('BB=/bin/busybox', 'BB=' + BUSYBOX, 1)
            if mirror:
                source = source.replace('\nRELEASE_MIRROR=\n', f'\nRELEASE_MIRROR={mirror}\n', 1)
            source += (
                f'\nCURL={curl}\nCA=/dev/null\nRUN_ROOT={root / "run"}\n'
                f'TARGET_FILE={root / "target"}\nchannel={channel}\n'
                'check_status_write() { :; }\n'
                'die() { echo "ERROR:$1" >&2; exit 1; }\n'
                'fetch_lock\nload_fetch_target\nselect_release_source\n'
                'printf "base=%s\\nlatest=%s\\n" "$RELEASE_BASE" "$url"\n'
                'resolve_dev_release || exit 1\nprintf "dev=%s\\n" "$url"\n'
            )
            script = root / 'fetcher'
            script.write_text(source)
            log = root / 'curl.log'
            env = os.environ | dict(HEALTH=health, CURL_LOG=str(log),
                                    TEST_TAG=TAG, TEST_SHA=SHA256)
            result = subprocess.run([BUSYBOX, 'sh', str(script)], env=env,
                                    capture_output=True, text=True, timeout=60)
            requested = log.read_text().splitlines() if log.exists() else []
            leftovers = sorted(p.name for p in update.iterdir() if p.name.startswith('.control-'))
            return result, dict(line.split('=', 1) for line in result.stdout.splitlines()
                                if '=' in line), requested, leftovers

    def test_default_asks_the_fork_releases_without_a_mirror_probe(self):
        result, out, requested, leftovers = self.run_selection('ok')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(out['base'], GITHUB)
        self.assertEqual(out['latest'], GITHUB + '/latest/download/libreecho-radar-puffin-dev.ota.tar')
        self.assertEqual(out['dev'], f'{GITHUB}/download/{TAG}/'
                         f'libreecho-radar-puffin-{TAG[len("radar-puffin-"):]}.ota.tar')
        self.assertEqual(requested, [GITHUB + '/download/radar-puffin-dev-channel/release-pointer-v3.txt'])
        self.assertEqual(leftovers, [])

    def test_no_upstream_host_is_ever_contacted(self):
        for channel in ('dev', 'stable'):
            with self.subTest(channel=channel):
                _, _, requested, _ = self.run_selection('ok', channel=channel)
                self.assertFalse([u for u in requested if 'dl.libreecho.org' in u or 'aslater3' in u], requested)

    def test_stable_channel_uses_the_fork_latest_alias(self):
        result, out, requested, _ = self.run_selection('ok', channel='stable')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(out['latest'], GITHUB + '/latest/download/libreecho-radar-puffin-stable.ota.tar')
        self.assertEqual(requested, [])

    def test_configured_healthy_mirror_is_used_for_every_request(self):
        result, out, requested, leftovers = self.run_selection('ok', mirror=MIRROR)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(out['base'], MIRROR)
        self.assertEqual(out['latest'], MIRROR + '/latest/download/libreecho-radar-puffin-dev.ota.tar')
        self.assertEqual(requested, [MIRROR + '/healthz',
                                     MIRROR + '/download/radar-puffin-dev-channel/release-pointer-v3.txt'])
        self.assertEqual(leftovers, [])

    def test_unhealthy_mirror_falls_back_to_the_fork_releases(self):
        for health in ('down', 'http500', 'wrong'):
            with self.subTest(health=health):
                result, out, requested, leftovers = self.run_selection(health, mirror=MIRROR)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(out['base'], GITHUB)
                self.assertTrue(out['dev'].startswith(GITHUB + '/download/' + TAG + '/'))
                self.assertEqual(requested[1], GITHUB + '/download/radar-puffin-dev-channel/release-pointer-v3.txt')
                self.assertEqual(leftovers, [])

    def test_generation_only_accepts_project_transports(self):
        for given, expected in (
            (GITHUB, GITHUB),
            ('https://dl.libreecho.org', GITHUB),
            ('https://github.com/aslater3/LibreEcho/releases', GITHUB),
            ('https://evil.invalid', GITHUB),
            ('', GITHUB),
        ):
            with self.subTest(given=given):
                head = GENERATION.read_text().split('\nfail() {', 1)[0]
                head = head.replace('BB=/bin/busybox', 'BB=' + BUSYBOX, 1)
                result = subprocess.run(
                    [BUSYBOX, 'sh', '-c', head + '\nprintf "%s" "$release_base"'],
                    env=os.environ | dict(RELEASE_BASE=given),
                    capture_output=True, text=True, timeout=30)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout, expected)


if __name__ == '__main__':
    unittest.main()
