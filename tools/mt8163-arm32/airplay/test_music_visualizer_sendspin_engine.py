#!/usr/bin/env python3
"""Music visualizer input through the real engine (audio_engine.c compiled in).

Sendspin (Music Assistant) audio reaches the engine through the framed sink,
not a media bus.  The visualizer's analysis tap must still hear it: a period
with only Sendspin frames is analysed (the tap carries those frames) and the
visualizer keeps running with non-zero band levels, while a period with no
media, AirPlay or Sendspin audio still stops it.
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

static struct source_bus sources[SOURCE_COUNT];
static int16_t sendspin[PERIOD_SIZE * OUTPUT_CHANNELS];
static struct music_visualizer vis;

static void tone(int16_t *dst, int period, double amp)
{
    size_t i;
    for (i = 0; i < PERIOD_SIZE; ++i) {
        int16_t v = (int16_t)lrint(amp * sin(2 * M_PI * 220.0 *
                   (double)(period * PERIOD_SIZE + i) / 48000.0));
        dst[2 * i] = v; dst[2 * i + 1] = v;
    }
}

static int any_level(void)
{
    unsigned int b;
    for (b = 0; b < AUDIO_VISUALIZER_BANDS; ++b)
        if (vis.levels[b]) return 1;
    return 0;
}

int main(void)
{
    size_t pb = PERIOD_SIZE * INPUT_CHANNELS * sizeof(int16_t), i;
    int p, fails = 0, nonzero = 0, level = 0;
    mixlog = fopen("/dev/null", "w");
    for (i = 0; i < SOURCE_COUNT; ++i) {
        sources[i].fd = -1; sources[i].capacity = pb * 2;
        sources[i].samples = calloc(1, pb * 2); sources[i].gain_q15 = 32768;
    }
    audio_visualizer_init(&vis.analyzer);
    music_feature_transport_init(&vis.transport, 1u, PERIOD_SIZE, DEFAULT_RATE);
    vis.feature_version = music_visualizer_feature_version();

    /* Only Sendspin plays: no bus has received anything. */
    for (p = 0; p < 40; ++p) {
        tone(sendspin, p, 32768 * 0.25);
        process_music_visualizer(&vis, sources, sendspin, PERIOD_SIZE);
        level |= any_level();
    }
    for (i = 0; i < PERIOD_SIZE * INPUT_CHANNELS; ++i)
        nonzero += vis.analysis[i] != 0;
    printf("sendspin only: %d non-zero analysis samples, levels %s\n",
           nonzero, level ? "non-zero" : "all zero");
    if (nonzero < (int)PERIOD_SIZE) { puts("FAIL: Sendspin frames missing from the analysis tap"); ++fails; }
    if (!level) { puts("FAIL: visualizer showed nothing for Sendspin audio"); ++fails; }
    for (i = 0; i < PERIOD_SIZE * INPUT_CHANNELS; ++i)
        if (vis.analysis[i] != sendspin[i]) { puts("FAIL: analysis tap differs from the Sendspin stage"); ++fails; break; }

    /* A short final Sendspin period only contributes its staged frames. */
    tone(sendspin, 41, 32768 * 0.25);
    music_analysis_period(sources, sendspin, 100, vis.analysis);
    if (vis.analysis[100 * OUTPUT_CHANNELS] != 0 || vis.analysis[99 * OUTPUT_CHANNELS] != sendspin[99 * OUTPUT_CHANNELS]) {
        puts("FAIL: a short Sendspin period was not cut at its staged frames"); ++fails;
    }

    /* Nothing plays: the visualizer stops and clears its levels. */
    process_music_visualizer(&vis, sources, sendspin, 0);
    if (any_level()) { puts("FAIL: visualizer kept levels with no music"); ++fails; }
    return fails != 0;
}
'''

def main() -> None:
    with tempfile.TemporaryDirectory(prefix="music-vis-sendspin.") as tmp:
        work = Path(tmp)
        (work / "tinyalsa").mkdir()
        (work / "tinyalsa/mixer.h").write_text(MIXER_H)
        (work / "tinyalsa/pcm.h").write_text(PCM_HEADER)
        (work / "STUBS.c").write_text(STUBS)
        src = work / "vis.c"
        src.write_text(DRIVER.replace("ENGINE", str(AIRPLAY / "audio_engine.c")).replace("STUBS.c", str(work / "STUBS.c")))
        exe = work / "vis"
        subprocess.run(["cc", "-std=c99", "-O2", "-w", "-ffunction-sections", "-fdata-sections", "-Wl,--gc-sections",
                        "-I", str(work), "-I", str(AIRPLAY), str(src), str(AIRPLAY / "audio_visualizer.c"), "-lm", "-o", str(exe)], check=True, timeout=180)
        subprocess.run([str(exe)], check=True, timeout=120)
    print("music_visualizer_sendspin_engine: Sendspin feeds the analysis tap, short period, stop on silence PASS")

if __name__ == "__main__":
    main()
