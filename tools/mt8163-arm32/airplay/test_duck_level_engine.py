#!/usr/bin/env python3
"""Owner media duck level and voice-turn duck hold (LibreEcho-UI #550).

audio_engine.c is compiled in.  The driver writes <root>/duck.volume and
<root>/duck.hold exactly as audiod and esphomed publish them, then drives the
engine's own apply_duck_settings() and mix_sources_frame():

- without duck.volume, media and Sendspin under a priority bus keep the
  compiled MEDIA_DUCK_Q15, bit for bit, and a fresh duck.hold ducks to it;
- with duck.volume N, media, AirPlay and Sendspin under a priority bus take
  N percent (0 mutes, 100 leaves them at unity); the priority bus itself and
  the alarm mute are unchanged;
- malformed or out-of-range duck.volume content means the compiled default;
- a fresh duck.hold ducks media with no priority audio, at the owner's level
  or the compiled one; a stale hold, one dated in the future, or one that is
  not a regular file does not;
- inside render_period() the duck fades instead of stepping: the full swing
  down takes DUCK_ATTACK_MS and back up DUCK_RELEASE_MS, monotonically and in
  small steps, an alarm fades media to silence, and a period with no media
  snaps to the target so music never starts mid-fade;
- duck.attack_ms (1..500) and duck.release_ms (10..3000) override the fade
  times per period; malformed or absent means the compiled ones.
"""
import subprocess, sys, tempfile
from pathlib import Path
AIRPLAY = Path(__file__).resolve().parent
sys.path.insert(0, str(AIRPLAY))
from test_audio_period_buffer import PCM_HEADER  # noqa: E402
from test_radar_speaker_equivalence import MIXER_H, STUBS  # noqa: E402

DRIVER = r'''
#define _GNU_SOURCE
#define main libreecho_audio_engine_main
#include "STUBS.c"
#include "ENGINE"
#undef main
#include <stdlib.h>
#include <stdio.h>
#include <sys/time.h>

static const char *root;
static int fails;
static struct source_bus sources[SOURCE_COUNT];

#define CHECK(cond, what) do { if (!(cond)) { printf("FAIL: %s\n", what); ++fails; } } while (0)

static void path_of(char *path, size_t size, const char *name)
{
    snprintf(path, size, "%s/%s", root, name);
}

static void put(const char *name, const char *text)
{
    char path[512]; FILE *f;
    path_of(path, sizeof(path), name);
    if (!text) { remove(path); rmdir(path); return; }
    f = fopen(path, "w"); fputs(text, f); fclose(f);
}

/* duck.hold with its mtime `age` seconds in the past (negative: future). */
static void hold(long age)
{
    char path[512]; struct timeval tv[2];
    put("duck.hold", "");
    path_of(path, sizeof(path), "duck.hold");
    gettimeofday(&tv[0], NULL);
    tv[0].tv_sec -= age; tv[1] = tv[0];
    utimes(path, tv);
}

/* Constant `value` on `bus` (or no audio with value 0 and ready 0). */
static void load(unsigned int bus, int16_t value, int ready)
{
    size_t pb = PERIOD_SIZE * INPUT_CHANNELS * sizeof(int16_t), i;
    int16_t *s = (int16_t *)sources[bus].samples;
    sources[bus].received = ready ? pb : 0;
    for (i = 0; i < PERIOD_SIZE * INPUT_CHANNELS; ++i) s[i] = value;
}

static void reset(void)
{
    size_t pb = PERIOD_SIZE * INPUT_CHANNELS * sizeof(int16_t), i;
    for (i = 0; i < SOURCE_COUNT; ++i) {
        free(sources[i].samples); memset(&sources[i], 0, sizeof(sources[i]));
        sources[i].fd = -1; sources[i].capacity = pb * 2; sources[i].samples = calloc(1, pb * 2);
        sources[i].gain_q15 = 32768;
    }
    avl_enabled = 0; avl_frame_q15 = 32768; reply_target_q15 = -1;
}

/* Media 10000 alone or under a 2000 system bus; returns the mixed frame. */
static int32_t media_mix(int priority)
{
    reset();
    load(SOURCE_MEDIA, 10000, 1);
    if (priority) load(SOURCE_SYSTEM, 2000, 1);
    apply_duck_settings(root);
    return mix_sources_frame(sources, NULL, 0, 7);
}

static int32_t sendspin_mix(int priority)
{
    static int16_t ss[PERIOD_SIZE * OUTPUT_CHANNELS];
    size_t i;
    reset();
    for (i = 0; i < PERIOD_SIZE * OUTPUT_CHANNELS; ++i) ss[i] = 10000;
    if (priority) load(SOURCE_SYSTEM, 2000, 1);
    apply_duck_settings(root);
    return mix_sources_frame(sources, ss, PERIOD_SIZE, 7);
}

int main(int argc, char **argv)
{
    const int32_t compiled = (int32_t)((10000 * MEDIA_DUCK_Q15) >> 15);
    (void)argc;
    root = argv[1];
    mixlog = fopen("/dev/null", "w");

    /* Engine default: no files, or a hold without a level. */
    put("duck.volume", NULL); put("duck.hold", NULL);
    CHECK(media_mix(0) == 10000, "media alone was changed");
    CHECK(media_mix(1) == compiled + 2000, "default duck is not MEDIA_DUCK_Q15");
    CHECK(sendspin_mix(1) == compiled + 2000, "default Sendspin duck is not MEDIA_DUCK_Q15");
    /* A voice-turn hold ducks at the compiled level too. */
    hold(0);
    CHECK(media_mix(0) == compiled, "a hold without duck.volume did not duck at the default");
    CHECK(sendspin_mix(0) == compiled, "a hold without duck.volume did not duck Sendspin");
    hold(10);
    CHECK(media_mix(0) == 10000, "a stale hold without duck.volume ducked media");
    put("duck.hold", NULL);

    /* Owner levels. */
    put("duck.volume", "5\n");
    CHECK(media_mix(1) == (int32_t)((10000LL * 1638) >> 15) + 2000, "duck 5 % not applied to media");
    CHECK(sendspin_mix(1) == (int32_t)((10000LL * 1638) >> 15) + 2000, "duck 5 % not applied to Sendspin");
    CHECK(media_mix(0) == 10000, "duck level applied with no priority audio");
    put("duck.volume", "0\n");
    CHECK(media_mix(1) == 2000, "duck 0 % did not mute media");
    put("duck.volume", "100\n");
    CHECK(media_mix(1) == 12000, "duck 100 % did not leave media at unity");
    put("duck.volume", "25");
    CHECK(media_mix(1) == (int32_t)((10000LL * 8192) >> 15) + 2000, "bare 25 rejected");
    /* AirPlay follows the same level. */
    put("duck.volume", "50\n");
    reset(); load(SOURCE_AIRPLAY, 10000, 1); load(SOURCE_SYSTEM, 2000, 1);
    apply_duck_settings(root);
    CHECK(mix_sources_frame(sources, NULL, 0, 3) == 5000 + 2000, "AirPlay not ducked to 50 %");
    /* The alarm still mutes media whatever the level. */
    reset(); load(SOURCE_MEDIA, 10000, 1); load(SOURCE_ALARM, 2000, 1);
    put("duck.volume", "100\n"); apply_duck_settings(root);
    CHECK(mix_sources_frame(sources, NULL, 0, 3) == 2000, "alarm no longer mutes media");

    /* Malformed content: compiled default. */
    {
        static const char *const bad[] = { "abc\n", "101\n", "-3\n", "50\n\n", " \n", "60x\n", "" };
        size_t k;
        for (k = 0; k < sizeof(bad) / sizeof(bad[0]); ++k) {
            put("duck.volume", bad[k]);
            if (media_mix(1) != compiled + 2000) { printf("FAIL: accepted duck.volume '%s'\n", bad[k]); ++fails; }
        }
    }

    /* Voice-turn hold at the owner's level. */
    put("duck.volume", "10\n");
    hold(0);
    CHECK(media_mix(0) == (int32_t)((10000LL * 3277) >> 15), "fresh hold did not duck media");
    CHECK(sendspin_mix(0) == (int32_t)((10000LL * 3277) >> 15), "fresh hold did not duck Sendspin");
    hold(2);
    CHECK(media_mix(0) != 10000, "a 2 s old hold was dropped");
    hold(10);
    CHECK(media_mix(0) == 10000, "a stale hold kept media ducked");
    hold(-60);
    CHECK(media_mix(0) == 10000, "a hold dated in the future ducked media");
    put("duck.hold", NULL);
    CHECK(media_mix(0) == 10000, "media stayed ducked after the hold was removed");
    {
        char path[512];
        path_of(path, sizeof(path), "duck.hold");
        mkdir(path, 0755);
        CHECK(media_mix(0) == 10000, "a directory counted as a hold");
        rmdir(path);
    }
    put("duck.volume", NULL);

    /* Fade: render_period() moves the applied factor a little each frame. */
    {
        static int16_t out[PERIOD_SIZE * OUTPUT_CHANNELS], ss[PERIOD_SIZE * OUTPUT_CHANNELS];
        static struct puffin_dynamics dynamics;
        static struct speaker_dsp speaker;
        const int32_t attack = (int32_t)(DEFAULT_RATE * DUCK_ATTACK_MS / 1000);
        const int32_t release = (int32_t)(DEFAULT_RATE * DUCK_RELEASE_MS / 1000);
        int32_t master = 32768, prev, now, n, worst = 0;

        puffin_dynamics_init(&dynamics); speaker_dsp_init(&speaker, 60);
        put("duck.hold", NULL); apply_duck_settings(root);
        reset(); load(SOURCE_MEDIA, 10000, 1);
        render_period(sources, NULL, 0, out, &dynamics, &speaker, 32768, &master);
        CHECK(media_duck_state_q23 == DUCK_UNITY_Q23, "media alone moved the duck fade");
        CHECK(media_duck_frame_q15 == -1, "render_period left a frame factor behind");
        /* Attack: a system bus appears over playing media. */
        load(SOURCE_SYSTEM, 2000, 1);
        prev = 32768;
        for (n = 1; n <= attack + 8; ++n) {
            media_duck_advance(media_duck_target_q15(sources));
            now = media_duck_frame_q15;
            if (now > prev) { CHECK(0, "attack was not monotonic"); break; }
            if (prev - now > worst) worst = prev - now;
            if (n == 1) CHECK(now < 32768 && now > 32700, "attack stepped instead of fading");
            if (n == attack / 2) CHECK(now > MEDIA_DUCK_Q15, "attack finished in half its time");
            prev = now;
        }
        CHECK(prev == MEDIA_DUCK_Q15, "attack did not settle on the duck level");
        CHECK(worst <= 32, "attack step is audible");
        CHECK(mix_sources_frame(sources, NULL, 0, 7) == compiled + 2000, "settled duck differs from the unfaded mix");
        /* Release: the bus empties and media comes back slowly. */
        load(SOURCE_SYSTEM, 0, 0);
        worst = 0;
        for (n = 1; n <= release + 8; ++n) {
            media_duck_advance(media_duck_target_q15(sources));
            now = media_duck_frame_q15;
            if (now < prev) { CHECK(0, "release was not monotonic"); break; }
            if (now - prev > worst) worst = now - prev;
            if (n == attack) CHECK(now < 32768 / 2, "release was as fast as the attack");
            if (n == release / 2) CHECK(now < 32768, "release finished in half its time");
            prev = now;
        }
        CHECK(prev == 32768, "release did not return to unity");
        CHECK(worst <= 4, "release step is audible");
        media_duck_frame_q15 = -1;
        /* One rendered period of attack lands partway, never past the level. */
        media_duck_state_q23 = DUCK_UNITY_Q23;
        load(SOURCE_SYSTEM, 2000, 1);
        render_period(sources, NULL, 0, out, &dynamics, &speaker, 32768, &master);
        CHECK(media_duck_state_q23 < DUCK_UNITY_Q23 && media_duck_state_q23 >= (MEDIA_DUCK_Q15 << 8),
              "render_period did not fade the duck");
        /* Sendspin counts as media for the fade. */
        reset(); load(SOURCE_SYSTEM, 2000, 1);
        for (n = 0; n < (int32_t)(PERIOD_SIZE * OUTPUT_CHANNELS); ++n) ss[n] = 10000;
        media_duck_state_q23 = DUCK_UNITY_Q23;
        render_period(sources, ss, PERIOD_SIZE, out, &dynamics, &speaker, 32768, &master);
        CHECK(media_duck_state_q23 < DUCK_UNITY_Q23 && media_duck_state_q23 >= (MEDIA_DUCK_Q15 << 8),
              "Sendspin did not fade under priority audio");
        /* An alarm fades media all the way out. */
        reset(); load(SOURCE_MEDIA, 10000, 1); load(SOURCE_ALARM, 2000, 1);
        for (n = 0; n < 4; ++n)
            render_period(sources, NULL, 0, out, &dynamics, &speaker, 32768, &master);
        CHECK(media_duck_state_q23 == 0, "alarm did not fade media to silence");
        /* No media in the period: snap, so later music starts at the target. */
        reset(); load(SOURCE_SYSTEM, 2000, 1);
        media_duck_state_q23 = DUCK_UNITY_Q23;
        render_period(sources, NULL, 0, out, &dynamics, &speaker, 32768, &master);
        CHECK(media_duck_state_q23 == (MEDIA_DUCK_Q15 << 8), "priority audio alone did not snap the duck");
        reset();
        render_period(sources, NULL, 0, out, &dynamics, &speaker, 32768, &master);
        CHECK(media_duck_state_q23 == DUCK_UNITY_Q23, "silence did not snap the duck back to unity");

        /* Fade times from duck.attack_ms / duck.release_ms, read per period. */
        put("duck.attack_ms", "100\n"); put("duck.release_ms", "1000\n");
        apply_duck_settings(root);
        CHECK(media_duck_attack_ms == 100 && media_duck_release_ms == 1000, "fade files not read");
        reset(); load(SOURCE_SYSTEM, 2000, 1);
        media_duck_state_q23 = DUCK_UNITY_Q23;
        for (n = 0; n < (int32_t)(DEFAULT_RATE * 100 / 1000) / 2; ++n)
            media_duck_advance(media_duck_target_q15(sources));
        CHECK(media_duck_frame_q15 > MEDIA_DUCK_Q15 + 4096, "100 ms attack ran at the compiled speed");
        for (n = 0; n < (int32_t)(DEFAULT_RATE * 100 / 1000); ++n)
            media_duck_advance(media_duck_target_q15(sources));
        CHECK(media_duck_frame_q15 == MEDIA_DUCK_Q15, "100 ms attack did not settle in its time");
        load(SOURCE_SYSTEM, 0, 0);
        for (n = 0; n < (int32_t)(DEFAULT_RATE * DUCK_RELEASE_MS / 1000) + 8; ++n)
            media_duck_advance(media_duck_target_q15(sources));
        CHECK(media_duck_frame_q15 < 32768, "1000 ms release ran at the compiled speed");
        for (n = 0; n < (int32_t)DEFAULT_RATE; ++n)
            media_duck_advance(media_duck_target_q15(sources));
        CHECK(media_duck_frame_q15 == 32768, "1000 ms release did not settle in its time");
        {
            static const char *const bad[][2] = {
                { "0\n", "9\n" }, { "501\n", "3001\n" }, { "abc\n", "-5\n" },
                { "40 \n", "400\n\n" }, { "", "" },
            };
            size_t k;
            for (k = 0; k < sizeof(bad) / sizeof(bad[0]); ++k) {
                put("duck.attack_ms", bad[k][0]); put("duck.release_ms", bad[k][1]);
                apply_duck_settings(root);
                if (media_duck_attack_ms != DUCK_ATTACK_MS || media_duck_release_ms != DUCK_RELEASE_MS) {
                    printf("FAIL: accepted fade '%s' '%s'\n", bad[k][0], bad[k][1]); ++fails;
                }
            }
        }
        put("duck.attack_ms", "1\n"); put("duck.release_ms", "3000\n"); apply_duck_settings(root);
        CHECK(media_duck_attack_ms == 1 && media_duck_release_ms == 3000, "fade bounds rejected");
        put("duck.attack_ms", NULL); put("duck.release_ms", NULL); apply_duck_settings(root);
        CHECK(media_duck_attack_ms == DUCK_ATTACK_MS && media_duck_release_ms == DUCK_RELEASE_MS,
              "removing the fade files did not restore the compiled times");
    }
    return fails != 0;
}
'''

def main() -> None:
    with tempfile.TemporaryDirectory(prefix="duck-level-engine.") as tmp:
        work = Path(tmp)
        (work / "tinyalsa").mkdir()
        (work / "tinyalsa/mixer.h").write_text(MIXER_H)
        (work / "tinyalsa/pcm.h").write_text(PCM_HEADER)
        (work / "STUBS.c").write_text(STUBS)
        (work / "run").mkdir()
        src = work / "duck.c"
        src.write_text(DRIVER.replace("ENGINE", str(AIRPLAY / "audio_engine.c")).replace("STUBS.c", str(work / "STUBS.c")))
        exe = work / "duck"
        subprocess.run(["cc", "-std=c99", "-O2", "-w", "-ffunction-sections", "-fdata-sections", "-Wl,--gc-sections",
                        "-I", str(work), "-I", str(AIRPLAY), str(src), "-lm", "-o", str(exe)], check=True, timeout=180)
        subprocess.run([str(exe), str(work / "run")], check=True, timeout=120)
    print("duck_level_engine: default, owner levels, AirPlay/Sendspin, alarm, malformed, voice-turn hold PASS")

if __name__ == "__main__":
    main()
