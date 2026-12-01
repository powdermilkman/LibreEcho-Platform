/*
 * Unit tests for the room equaliser (speaker_room.h) and its place in both
 * speaker chains: room.conf parsing is exact, a filter cuts where it should,
 * no correction is bit transparent, and a live change does not click.
 */
#define _POSIX_C_SOURCE 200809L

#include <math.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "speaker_dsp.h"
#include "biscuit_speaker_dsp.h"
#include "speaker_room.h"
#include "speaker_correction.h"

#define TEST_TWO_PI 6.28318530717958647692
#define RATE 48000.0

static int failures;

static void check(int cond, const char *what)
{
	printf("  %s %s\n", cond ? "ok  " : "FAIL", what);
	if (!cond)
		failures++;
}

static int parse(const char *body, struct speaker_room *r)
{
	char text[512];

	snprintf(text, sizeof(text), "%s", body);
	return speaker_room_parse(text, r);
}

static void test_parse(void)
{
	struct speaker_room r;

	printf("room.conf parsing\n");
	check(parse("schema=1\nfilters=2\npeq1=63,4.5,-6.5\npeq2=118.5,2,-3\n", &r) &&
	      r.count == 2 && fabsf(r.f[0].fc_hz - 63.0f) < 1e-3f &&
	      fabsf(r.f[1].gain_db + 3.0f) < 1e-3f, "two filters accepted");
	check(parse("peq1=63,4,-6\nfilters=1\nschema=1", &r) && r.count == 1,
	      "keys in any order");
	check(parse("schema=1\nfilters=0\n", &r) && r.count == 0, "zero filters is none");
	check(!parse("schema=2\nfilters=0\n", &r) && r.count == 0, "unknown schema rejected");
	check(!parse("schema=1\nfilters=2\npeq1=63,4,-6\n", &r) && r.count == 0,
	      "missing filter rejected");
	check(!parse("schema=1\nfilters=1\npeq1=63,4,-6\npeq2=80,4,-6\n", &r),
	      "extra filter rejected");
	check(!parse("schema=1\nfilters=1\npeq1=63,4,-6\npeq1=63,4,-6\n", &r),
	      "duplicate key rejected");
	check(!parse("schema=1\nfilters=9\n", &r), "more than eight rejected");
	check(!parse("schema=1\nfilters=1\npeq1=10,4,-6\n", &r), "fc below 20 Hz rejected");
	check(!parse("schema=1\nfilters=1\npeq1=63,20,-6\n", &r), "Q above 16 rejected");
	check(!parse("schema=1\nfilters=1\npeq1=63,4,-20\n", &r), "cut beyond -15 dB rejected");
	check(!parse("schema=1\nfilters=1\npeq1=63,4,+7\n", &r), "boost beyond +6 dB rejected");
	check(!parse("schema=1\nfilters=1\npeq1=63,4,-6x\n", &r), "trailing junk rejected");
	check(!parse("schema=1\nfilters=1\npeq1=63,4\n", &r), "short filter rejected");
	check(!parse("schema=1\nfilters=1\npeq1=nan,4,-6\n", &r), "nan rejected");
	check(!parse("schema=1\nfilters=1\npeq1=63,4,-6\nbass_db=1\n", &r),
	      "unknown key rejected");
	check(!parse("", &r), "empty file rejected");
}

/* RMS gain in dB of the stage at hz, after settling. */
static double stage_gain_db(const struct speaker_room *r, double hz)
{
	struct speaker_room_eq eq;
	double in = 0.0, out = 0.0;
	int n;

	speaker_room_init(&eq);
	speaker_room_set(&eq, r);
	for (n = 0; n < 96000; ++n) {
		double x = sin(TEST_TWO_PI * hz * n / RATE) * 8000.0;
		double y = speaker_room_process(&eq, x);

		if (n >= 48000) {
			in += x * x;
			out += y * y;
		}
	}
	return 10.0 * log10(out / in);
}

static void test_response(void)
{
	struct speaker_room r;
	double g;

	printf("filter response\n");
	parse("schema=1\nfilters=1\npeq1=63,5,-8\n", &r);
	g = stage_gain_db(&r, 63.0);
	check(fabs(g + 8.0) < 0.2, "-8 dB at the 63 Hz centre");
	check(fabs(speaker_room_response_db(&r, 63.0) - g) < 0.2,
	      "analytic response matches the run");
	check(fabs(stage_gain_db(&r, 250.0)) < 0.3, "two octaves up is untouched");
	check(fabs(stage_gain_db(&r, 1000.0)) < 0.05, "1 kHz is untouched");
	parse("schema=1\nfilters=1\npeq1=40,8,-12\n", &r);
	check(fabs(stage_gain_db(&r, 40.0) + 12.0) < 0.3, "narrow 40 Hz cut is accurate");
}

static void test_transparent(void)
{
	struct speaker_dsp a, b;
	struct speaker_room none;
	int n, same = 1;

	printf("no correction\n");
	speaker_dsp_init(&a, 60);
	speaker_dsp_init(&b, 60);
	speaker_room_none(&none);
	speaker_dsp_set_room(&b, &none);
	for (n = 0; n < 48000; ++n) {
		float x = (float)(sin(TEST_TWO_PI * 97.0 * n / RATE) * 12000.0 +
				  sin(TEST_TWO_PI * 3100.0 * n / RATE) * 4000.0);

		if (speaker_dsp_process_f(&a, x) != speaker_dsp_process_f(&b, x))
			same = 0;
	}
	check(same, "speaker chain with no room filters is bit identical");
}

static void test_fade(void)
{
	struct speaker_room_eq eq;
	struct speaker_room on, off;
	double prev = 0.0, worst = 0.0;
	int n;

	printf("live change\n");
	parse("schema=1\nfilters=2\npeq1=50,6,-12\npeq2=90,6,-10\n", &on);
	speaker_room_none(&off);
	speaker_room_init(&eq);
	speaker_room_set(&eq, &off);
	for (n = 0; n < 48000; ++n) {
		double x = sin(TEST_TWO_PI * 50.0 * n / RATE) * 8000.0, y, d;

		if (n == 12000)
			speaker_room_fade(&eq, &on);
		if (n == 12500)
			speaker_room_fade(&eq, &off); /* queued behind the first fade */
		y = speaker_room_process(&eq, x);
		d = fabs(y - prev);
		if (n > 0 && d > worst)
			worst = d;
		prev = y;
	}
	/* A 50 Hz sine at 8000 moves at most ~52 per sample. */
	check(worst < 80.0, "no step larger than the signal's own slope");
	check(eq.on == 0 && eq.fade == 0 && !eq.pending, "queued change ends with no filters");
}

static void test_biscuit(void)
{
	struct biscuit_dsp d;
	struct speaker_room r;
	double in = 0.0, out = 0.0;
	int n;

	printf("biscuit chain\n");
	biscuit_dsp_init(&d, 50);
	parse("schema=1\nfilters=1\npeq1=200,4,-9\n", &r);
	biscuit_dsp_set_room(&d, &r);
	biscuit_dsp_set_volume(&d, -1); /* re-init path keeps the room stage */
	check(d.room.on == 1, "room stage survives the volume re-init");
	for (n = 0; n < 96000; ++n) {
		double x = sin(TEST_TWO_PI * 200.0 * n / RATE) * 2000.0;
		double y = speaker_room_process(&d.room, x);

		if (n >= 48000) {
			in += x * x;
			out += y * y;
		}
	}
	check(fabs(10.0 * log10(out / in) + 9.0) < 0.3, "biscuit room stage cuts 9 dB");
}

static void test_speaker_correction(void)
{
	struct speaker_room r;

	printf("speaker correction\n");
	speaker_correction_builtin(0, &r);
	check(r.count == SPEAKER_CORRECTION_RADAR_COUNT && r.count <= SPEAKER_ROOM_MAX_FILTERS,
	      "Radar table fits the stage");
	speaker_correction_builtin(1, &r);
	check(r.count == SPEAKER_CORRECTION_BISCUIT_COUNT && r.count <= SPEAKER_ROOM_MAX_FILTERS,
	      "Dot table fits the stage");
}

int main(void)
{
	test_parse();
	test_response();
	test_transparent();
	test_fade();
	test_biscuit();
	test_speaker_correction();
	if (failures) {
		printf("%d failure(s)\n", failures);
		return 1;
	}
	printf("all room equaliser tests passed\n");
	return 0;
}
