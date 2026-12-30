// Offline comparison only; no wall clock, display, firmware or I/O.
// native_port.c:63–73 counts from the first whole monotonic second. Inputs
// use that origin (not absolute radio uptime). The guard rejects second
// 4,294,967, slightly BEFORE the unsigned millisecond counter would wrap.
const ORIGINAL_LIMIT_MS = 4_294_967_000;
const PAGE_MS = 7_000;
const FRESH_MS = 90_000;
const DIM_MS = 30_000;

function validate(event) {
  if (!event || !['title', 'clear', 'standby', 'clock', 'frame'].includes(event.kind)) {
    throw new TypeError('Invalid display event');
  }
  if (!Number.isSafeInteger(event.time) || event.time < 0) {
    throw new RangeError('Expected nonnegative safe integer milliseconds');
  }
  if (event.pages !== undefined &&
      (!Number.isInteger(event.pages) || event.pages < 1 || event.pages > 64)) {
    throw new RangeError('Expected 1 to 64 pages');
  }
}

// original/wide indicate patch eligibility, not whether the screen is lit.
// page, clockFresh and dim describe the wider simulation, which stays exact
// only up to Number.MAX_SAFE_INTEGER ms, not the entire uint64 range.
// "title" denotes a new playback label, not a repeat notification. Its pages
// model the station line (native_render.c:58–66); the separate song row
// advances every 5 s in firmware. "clock" assumes an enabled, synchronized
// clock sample; "standby" models the active clock view, not a metadata event.
export function timeline(events) {
  if (!Array.isArray(events)) throw new TypeError('Expected display events');
  const result = [];
  let previous = 0, labelAt = null, clockAt = null, standbyAt = null, pages = 1;
  for (const event of events) {
    validate(event);
    const {time, kind} = event;
    const reset = time < previous;
    previous = time;
    if (reset) {
      // A backward tick is not a wrap. Reject this frame; subsequent input
      // starts a new simulated renderer lifecycle (display_engine.c:50–54).
      labelAt = clockAt = standbyAt = null;
      pages = 1;
    } else if (kind === 'clear') {
      labelAt = standbyAt = null;
    } else if (kind === 'title') {
      labelAt = time;
      pages = event.pages ?? 1;
      standbyAt = null;
    } else if (kind === 'clock') {
      clockAt = time;
    } else if (kind === 'standby') {
      standbyAt ??= time;
      labelAt = null;
    }

    // native_port.c:191–197 and display_engine.c:116–124. A new valid clock
    // sample does not restart the standby dimmer. Stale time delegates to
    // stock in standby but does not suppress valid playback metadata.
    const clockFresh = clockAt !== null && time - clockAt <= FRESH_MS;
    const dim = standbyAt !== null && clockFresh && time - standbyAt >= DIM_MS;
    const page = labelAt === null ? null : 1 + Math.floor(((time - labelAt) % (pages * PAGE_MS)) / PAGE_MS);
    const wide = page !== null || (standbyAt !== null && clockFresh);
    const original = wide && time < ORIGINAL_LIMIT_MS;
    let reason = 'NO_CONTENT';
    if (reset) reason = 'TIME_RESET';
    else if (wide && !original) reason = 'ORIGINAL_LIMIT';
    else if (page !== null) reason = 'PLAYBACK';
    else if (standbyAt !== null) reason = !clockFresh ? 'CLOCK_STALE' : dim ? 'STANDBY_DIM' : 'STANDBY';
    result.push({time, original, wide, page, clockFresh, dim, reason});
  }
  return result;
}
