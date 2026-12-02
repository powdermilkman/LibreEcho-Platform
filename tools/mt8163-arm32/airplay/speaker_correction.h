#ifndef LIBREECHO_SPEAKER_CORRECTION_H
#define LIBREECHO_SPEAKER_CORRECTION_H

/*
 * Speaker correction: a fixed EQ for the speaker itself, the same on every
 * unit of a model, measured once with a measurement microphone (close and
 * quasi-anechoic, so the room does not enter it).  It is what is left of the
 * vendor's tuning job after the stock-derived loudness EQ, parametric EQ and
 * protection: the room is the room equaliser's job (speaker_room.h), taste
 * is the owner equaliser's.
 *
 * Until a model is measured its table is empty, which is the stock chain
 * sample for sample.  Tuning on a dev unit needs no rebuild: put a
 * <runtime root>/speaker.conf in the room.conf format (speaker_room.h) and
 * the engine uses it instead of the table, reads it at playback start and
 * crossfades changes while playing.  Bake the result in here when it is done.
 *
 * Order on the mono bus: loudness EQ -> stock parametric EQ -> speaker
 * correction -> owner equaliser -> room equaliser -> boost -> protection.
 */

#include "speaker_room.h"

/* Echo 2 (Radar-Puffin).  Not measured yet: no filters. */
static const struct speaker_room_filter speaker_correction_radar[1] = { { 0.0f, 0.0f, 0.0f } };
#define SPEAKER_CORRECTION_RADAR_COUNT 0

/* Echo Dot 2 (biscuit).  Not measured yet: no filters. */
static const struct speaker_room_filter speaker_correction_biscuit[1] = { { 0.0f, 0.0f, 0.0f } };
#define SPEAKER_CORRECTION_BISCUIT_COUNT 0

/* The built-in correction for a chain. */
static inline void speaker_correction_builtin(int biscuit, struct speaker_room *out)
{
	const struct speaker_room_filter *t = biscuit ? speaker_correction_biscuit : speaker_correction_radar;
	int n = biscuit ? SPEAKER_CORRECTION_BISCUIT_COUNT : SPEAKER_CORRECTION_RADAR_COUNT, i;

	speaker_room_none(out);
	for (i = 0; i < n && i < SPEAKER_ROOM_MAX_FILTERS; ++i)
		out->f[i] = t[i];
	out->count = i;
}

#endif /* LIBREECHO_SPEAKER_CORRECTION_H */
