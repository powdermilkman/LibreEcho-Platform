#!/usr/bin/env python3
"""AEC reference activity through the real engine (audio_engine.c compiled in).

Sendspin (Music Assistant) audio reaches the engine through the framed sink,
not a media bus.  The AEC reference packet's activity mask must still say
media is playing for a period with staged Sendspin frames, or waked treats
the reference as idle, skips echo cancellation and the wake word hears raw
music.  With no bus and no Sendspin frames the mask stays empty, and the
mask the playback loop and the first period hand to the reference come from
the Sendspin-aware helper.
"""
import re, subprocess, sys, tempfile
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

static struct source_bus sources[SOURCE_COUNT];

int main(void)
{
    size_t pb = PERIOD_SIZE * INPUT_CHANNELS * sizeof(int16_t), i;
    int fails = 0;
    unsigned int idle, music, tail;
    mixlog = fopen("/dev/null", "w");
    for (i = 0; i < SOURCE_COUNT; ++i) {
        sources[i].fd = -1; sources[i].capacity = pb * 2;
        sources[i].samples = calloc(1, pb * 2); sources[i].gain_q15 = 32768;
    }
    idle = reference_activity_mask(sources, 0);
    music = reference_activity_mask(sources, PERIOD_SIZE);
    tail = reference_activity_mask(sources, 100);
    printf("no audio: mask %u; Sendspin period: mask %u; short final period: mask %u\n",
           idle, music, tail);
    if (idle != 0u) { puts("FAIL: idle engine reported activity"); ++fails; }
    if (!(music & PLAYBACK_BUS_MEDIA)) { puts("FAIL: Sendspin period not marked as media"); ++fails; }
    if (!(tail & PLAYBACK_BUS_MEDIA)) { puts("FAIL: short Sendspin period not marked as media"); ++fails; }
    return fails != 0;
}
'''

def main() -> None:
    engine = (AIRPLAY / "audio_engine.c").read_text()
    # Every mask handed to the reference (write_period and the Sendspin
    # writer) and the first period's mask must be the Sendspin-aware one.
    calls = re.findall(r"(?:write_period|sendspin_write_and_account)\((?:[^;]|\n)*?\);", engine)
    for call in calls:
        if "ready_activity_mask" in call:
            raise SystemExit("FAIL: a reference write uses the bus-only activity mask:\n" + call)
    if "*activity_mask = ready_activity_mask(" in engine:
        raise SystemExit("FAIL: the first period uses the bus-only activity mask")
    with tempfile.TemporaryDirectory(prefix="aec-ref-sendspin.") as tmp:
        work = Path(tmp)
        (work / "tinyalsa").mkdir()
        (work / "tinyalsa/mixer.h").write_text(MIXER_H)
        (work / "tinyalsa/pcm.h").write_text(PCM_HEADER)
        (work / "STUBS.c").write_text(STUBS)
        src = work / "ref.c"
        src.write_text(DRIVER.replace("ENGINE", str(AIRPLAY / "audio_engine.c")).replace("STUBS.c", str(work / "STUBS.c")))
        exe = work / "ref"
        subprocess.run(["cc", "-std=c99", "-O2", "-w", "-ffunction-sections", "-fdata-sections", "-Wl,--gc-sections",
                        "-I", str(work), "-I", str(AIRPLAY), str(src), str(AIRPLAY / "audio_visualizer.c"), "-lm", "-o", str(exe)], check=True, timeout=180)
        subprocess.run([str(exe)], check=True, timeout=120)
    print("aec_reference_sendspin_engine: Sendspin periods mark the AEC reference as media PASS")

if __name__ == "__main__":
    main()
