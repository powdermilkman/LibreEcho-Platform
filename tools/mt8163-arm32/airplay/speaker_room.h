#ifndef LIBREECHO_SPEAKER_ROOM_H
#define LIBREECHO_SPEAKER_ROOM_H

/*
 * Room equaliser: up to SPEAKER_ROOM_MAX_FILTERS peaking filters measured for
 * the room the Echo stands in (LibreEcho-UI's room calibration page fits them
 * from a phone recording of a sweep).  The settings file is published into
 * the audio runtime root (room.conf), read at playback start and re-read while
 * playing when its stat changes, exactly like tone.conf.  A missing file, or
 * any file that does not parse exactly, is no room correction (the stock
 * chain bit for bit).
 *
 * Schema 1:
 *
 *   schema=1
 *   filters=<0..8>
 *   peq1=<fc Hz>,<Q>,<gain dB>
 *   ...
 *   peqN=<fc Hz>,<Q>,<gain dB>
 *
 * fc 20..20000 Hz, Q 0.3..16, gain -15..+6 dB.  Every key appears exactly
 * once, peq1..peqN for exactly N = filters, in any order, with no other keys.
 * A file with any error is rejected whole.
 *
 * The stage sits on the mono bus right after the owner equaliser and before
 * the boost and the chain's protection (MBCL / limiters), so a boost here
 * cannot bypass the protection.  It runs in double precision: the filters are
 * narrow and low (room modes, typically 40-300 Hz), where single-precision
 * biquads at 48 kHz lose accuracy.  A live change crossfades the old and the
 * new filter set over SPEAKER_ROOM_FADE_FRAMES, like the owner equaliser.
 */

#include <errno.h>
#include <math.h>
#include <stdlib.h>
#include <string.h>

#define SPEAKER_ROOM_MAX_FILTERS 8
#define SPEAKER_ROOM_RATE 48000.0
#define SPEAKER_ROOM_FADE_FRAMES 2048
#define SPEAKER_ROOM_MIN_FC 20.0
#define SPEAKER_ROOM_MAX_FC 20000.0
#define SPEAKER_ROOM_MIN_Q 0.3
#define SPEAKER_ROOM_MAX_Q 16.0
#define SPEAKER_ROOM_MIN_DB -15.0
#define SPEAKER_ROOM_MAX_DB 6.0

struct speaker_room_filter {
	float fc_hz;
	float q;
	float gain_db;
};

struct speaker_room {
	int count;
	struct speaker_room_filter f[SPEAKER_ROOM_MAX_FILTERS];
};

struct speaker_room_biquad {
	double b0, b1, b2, a1, a2;
	double z1, z2; /* transposed direct form II state */
};

struct speaker_room_eq {
	struct speaker_room_biquad band[SPEAKER_ROOM_MAX_FILTERS];
	struct speaker_room_biquad next[SPEAKER_ROOM_MAX_FILTERS];
	struct speaker_room cur;
	struct speaker_room pending_room;
	int on, next_on; /* number of filters that run */
	int fade;        /* frames left in the crossfade, 0 when steady */
	int pending;
};

static inline void speaker_room_none(struct speaker_room *r)
{
	memset(r, 0, sizeof(*r));
}

static inline int speaker_room_same(const struct speaker_room *a,
				    const struct speaker_room *b)
{
	int i;

	if (a->count != b->count)
		return 0;
	for (i = 0; i < a->count; ++i)
		if (a->f[i].fc_hz != b->f[i].fc_hz || a->f[i].q != b->f[i].q ||
		    a->f[i].gain_db != b->f[i].gain_db)
			return 0;
	return 1;
}

static inline int speaker_room_number(const char *text, char stop, double lo,
				      double hi, double *out, const char **end)
{
	char *e;
	double v;

	errno = 0;
	v = strtod(text, &e);
	if (errno || e == text || *e != stop || !isfinite(v) || v < lo || v > hi)
		return 0;
	*out = v;
	*end = e;
	return 1;
}

/* "<fc>,<q>,<gain>" exactly. */
static inline int speaker_room_parse_filter(const char *text,
					    struct speaker_room_filter *f)
{
	double fc, q, g;
	const char *p = text, *e;

	if (!speaker_room_number(p, ',', SPEAKER_ROOM_MIN_FC, SPEAKER_ROOM_MAX_FC, &fc, &e))
		return 0;
	p = e + 1;
	if (!speaker_room_number(p, ',', SPEAKER_ROOM_MIN_Q, SPEAKER_ROOM_MAX_Q, &q, &e))
		return 0;
	p = e + 1;
	if (!speaker_room_number(p, '\0', SPEAKER_ROOM_MIN_DB, SPEAKER_ROOM_MAX_DB, &g, &e))
		return 0;
	f->fc_hz = (float)fc;
	f->q = (float)q;
	f->gain_db = (float)g;
	return 1;
}

/* Parses a complete room.conf body in place (text is modified by strtok_r).
 * Returns 1 when valid and stores the result in *out, 0 when rejected.  On
 * rejection *out is left empty (no correction). */
static inline int speaker_room_parse(char *text, struct speaker_room *out)
{
	struct speaker_room r;
	int seen_schema = 0, seen_count = 0, count = -1, i;
	int seen[SPEAKER_ROOM_MAX_FILTERS] = { 0 };
	char *line, *save = NULL;

	speaker_room_none(&r);
	for (line = strtok_r(text, "\n", &save); line;
	     line = strtok_r(NULL, "\n", &save)) {
		char *value = strchr(line, '=');

		if (!value)
			goto reject;
		*value++ = '\0';
		if (!strcmp(line, "schema")) {
			if (seen_schema++ || strcmp(value, "1"))
				goto reject;
		} else if (!strcmp(line, "filters")) {
			if (seen_count++ || value[0] < '0' ||
			    value[0] > '0' + SPEAKER_ROOM_MAX_FILTERS || value[1])
				goto reject;
			count = value[0] - '0';
		} else if (!strncmp(line, "peq", 3) && line[3] >= '1' &&
			   line[3] <= '0' + SPEAKER_ROOM_MAX_FILTERS && !line[4]) {
			int k = line[3] - '1';

			if (seen[k]++ || !speaker_room_parse_filter(value, &r.f[k]))
				goto reject;
		} else {
			goto reject;
		}
	}
	if (!seen_schema || !seen_count)
		goto reject;
	for (i = 0; i < SPEAKER_ROOM_MAX_FILTERS; ++i)
		if (seen[i] != (i < count))
			goto reject;
	r.count = count;
	*out = r;
	return 1;

reject:
	speaker_room_none(out);
	return 0;
}

/* RBJ peaking filter at SPEAKER_ROOM_RATE. */
static inline void speaker_room_design(struct speaker_room_biquad *bq,
				       const struct speaker_room_filter *f)
{
	double a = pow(10.0, (double)f->gain_db / 40.0);
	double w = 6.28318530717958647692 * (double)f->fc_hz / SPEAKER_ROOM_RATE;
	double cw = cos(w), alpha = sin(w) / (2.0 * (double)f->q);
	double a0 = 1.0 + alpha / a;

	bq->b0 = (1.0 + alpha * a) / a0;
	bq->b1 = (-2.0 * cw) / a0;
	bq->b2 = (1.0 - alpha * a) / a0;
	bq->a1 = (-2.0 * cw) / a0;
	bq->a2 = (1.0 - alpha / a) / a0;
	bq->z1 = 0.0;
	bq->z2 = 0.0;
}

/* Designs the filters of r into out; returns how many run (all of them:
 * a 0 dB filter still designs to unity, so it is skipped by count only when
 * every filter is flat). */
static inline int speaker_room_design_all(struct speaker_room_biquad *out,
					  const struct speaker_room *r)
{
	int i, any = 0;

	for (i = 0; i < r->count; ++i) {
		speaker_room_design(&out[i], &r->f[i]);
		if (r->f[i].gain_db != 0.0f)
			any = 1;
	}
	return any ? r->count : 0;
}

static inline void speaker_room_init(struct speaker_room_eq *eq)
{
	memset(eq, 0, sizeof(*eq));
}

/* Apply a filter set at once (playback start).  Filter history carries over
 * for filters in the same slot. */
static inline void speaker_room_set(struct speaker_room_eq *eq,
				    const struct speaker_room *r)
{
	struct speaker_room_biquad band[SPEAKER_ROOM_MAX_FILTERS];
	int i;

	memset(band, 0, sizeof(band));
	eq->cur = *r;
	eq->on = speaker_room_design_all(band, r);
	for (i = 0; i < SPEAKER_ROOM_MAX_FILTERS; ++i) {
		band[i].z1 = eq->band[i].z1;
		band[i].z2 = eq->band[i].z2;
		eq->band[i] = band[i];
	}
	eq->fade = 0;
	eq->pending = 0;
}

static inline void speaker_room_start_fade(struct speaker_room_eq *eq,
					   const struct speaker_room *r)
{
	if (speaker_room_same(r, &eq->cur))
		return;
	eq->cur = *r;
	memset(eq->next, 0, sizeof(eq->next));
	/* The new set starts from rest; its output enters at zero weight. */
	eq->next_on = speaker_room_design_all(eq->next, r);
	eq->fade = SPEAKER_ROOM_FADE_FRAMES;
}

/* Change the filter set during playback without a click. */
static inline void speaker_room_fade(struct speaker_room_eq *eq,
				     const struct speaker_room *r)
{
	if (eq->fade > 0) {
		eq->pending_room = *r;
		eq->pending = 1;
		return;
	}
	speaker_room_start_fade(eq, r);
}

static inline double speaker_room_run(struct speaker_room_biquad *band, int on,
				      double x)
{
	int i;

	for (i = 0; i < on; ++i) {
		struct speaker_room_biquad *bq = &band[i];
		double y = bq->b0 * x + bq->z1;

		bq->z1 = bq->b1 * x - bq->a1 * y + bq->z2;
		bq->z2 = bq->b2 * x - bq->a2 * y;
		x = y;
	}
	return x;
}

static inline double speaker_room_process(struct speaker_room_eq *eq, double x)
{
	double y;

	if (!eq->on && !eq->fade)
		return x; /* no correction: the stock chain */
	y = speaker_room_run(eq->band, eq->on, x);
	if (eq->fade > 0) {
		double next = speaker_room_run(eq->next, eq->next_on, x);
		double fraction = (double)(SPEAKER_ROOM_FADE_FRAMES - eq->fade + 1) /
			(double)SPEAKER_ROOM_FADE_FRAMES;

		y += (next - y) * fraction;
		if (--eq->fade == 0) {
			memcpy(eq->band, eq->next, sizeof(eq->band));
			eq->on = eq->next_on;
			if (eq->pending) {
				eq->pending = 0;
				speaker_room_start_fade(eq, &eq->pending_room);
			}
		}
	}
	return y;
}

/* Magnitude of the filter set at f Hz in dB (for tests and logs). */
static inline double speaker_room_response_db(const struct speaker_room *r, double f)
{
	double w = 6.28318530717958647692 * f / SPEAKER_ROOM_RATE, total = 0.0;
	int i;

	for (i = 0; i < r->count; ++i) {
		struct speaker_room_biquad bq;
		double cr, ci, nr, ni, dr, di;

		speaker_room_design(&bq, &r->f[i]);
		cr = cos(w);
		ci = -sin(w);
		/* z^-1 = cr + i ci, z^-2 = cos 2w - i sin 2w */
		nr = bq.b0 + bq.b1 * cr + bq.b2 * cos(2.0 * w);
		ni = bq.b1 * ci - bq.b2 * sin(2.0 * w);
		dr = 1.0 + bq.a1 * cr + bq.a2 * cos(2.0 * w);
		di = bq.a1 * ci - bq.a2 * sin(2.0 * w);
		total += 10.0 * log10((nr * nr + ni * ni) / (dr * dr + di * di));
	}
	return total;
}

#endif /* LIBREECHO_SPEAKER_ROOM_H */
