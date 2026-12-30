// Keep both channels on the same sample clock. No server, codec plug-in or network sink.
export const MAX_BYTES = 6_000_000;

export function decodeStereo(buffer) {
  const view = new DataView(buffer);
  const u32 = n => view.getUint32(n, true);
  const u16 = n => view.getUint16(n, true);
  const tag = n => String.fromCharCode(...new Uint8Array(buffer, n, 4));
  const len = view.byteLength;
  if (len < 48 || len > MAX_BYTES || tag(0) !== "RIFF" || tag(8) !== "WAVE" || u32(4) !== len - 8)
    throw Error("WAVE_SIZE");
  let rate = 0, pos = 0, frames = 0, chunks = 0;
  for (let i = 12; i < len;) {
    if (++chunks > 64 || i + 8 > len) throw Error("WAVE_HEADER");
    const type = tag(i), size = u32(i + 4), start = i + 8;
    i = start + size + size % 2;
    if (i > len) throw Error("WAVE_TRUNCATED");
    if (type === "fmt ") {
      if (rate || size < 16 || u16(start) !== 1 || u16(start+2) !== 2 ||
          u16(start+12) !== 4 || u16(start+14) !== 16) throw Error("PCM16_STEREO_ONLY");
      rate = u32(start+4);
      if (![44100, 48000].includes(rate) || u32(start+8) !== rate * 4) throw Error("SAMPLE_RATE");
    } else if (type === "data") {
      if (!rate || pos || !size || size % 4 || size > 30 * rate * 4) throw Error("WAVE_DATA");
      pos = start;
      frames = size / 4;
    }
  }
  if (!pos) throw Error("WAVE_EMPTY");
  const left = new Int16Array(frames), right = new Int16Array(frames);
  for (let i = 0; i < frames; i++, pos += 4) {
    left[i] = view.getInt16(pos, true);
    right[i] = view.getInt16(pos+2, true);
  }
  return {rate, left, right};
}

export function marker() {
  const rate = 48000, left = new Int16Array(rate * 2), right = new Int16Array(left.length);
  for (let i = 0; i < rate/4; i++) {
    // Smooth signal edges avoid clicks. First left, one second later right.
    const pulse = 11000 * Math.sin(2*Math.PI*600*i/rate) * Math.sin(4*Math.PI*i/rate)**2;
    left[i] = right[i + rate] = Math.round(pulse);
  }
  return {rate, left, right};
}

export function split({rate, left, right}, {swap = false, gainL = 100, gainR = 100, delay = 0} = {}) {
  if (!(left instanceof Int16Array && right instanceof Int16Array) || !left.length ||
      left.length !== right.length || ![44100,48000].includes(rate) || left.length > 30*rate ||
      !Number.isInteger(delay) || Math.abs(delay) > 100 || typeof swap !== "boolean" ||
      ![gainL, gainR].every(x => Number.isInteger(x) && x >= 0 && x <= 100)) throw Error("CHANNEL_SETTINGS");
  const shift = Math.round(rate * Math.abs(delay) / 1000);
  const output = (input, skip, gain) => {
    const samples = new Int16Array(input.length + shift);
    for (let i = 0; i < input.length; i++) samples[i + skip] = Math.round(input[i] * gain / 100);
    return samples;
  };
  return {rate, left: output(swap ? right : left, delay < 0 ? shift : 0, gainL),
    right: output(swap ? left : right, delay > 0 ? shift : 0, gainR)};
}

// A 10 ms block has exactly six periods at 600 Hz at either allowed
// sample rate. Compare its energy with the in-phase and quadrature energy
// of the marker, allowing an unknown phase but not an arbitrary onset.
function measureSide(samples, rate) {
  const block = rate / 100, frames = Math.floor(samples.length / block);
  const sine = Float64Array.from({length:block}, (_,i) => Math.sin(2*Math.PI*600*i/rate));
  const cosine = Float64Array.from({length:block}, (_,i) => Math.cos(2*Math.PI*600*i/rate));
  const energy = new Float64Array(frames);
  let total = 0, peak = 0, maximum = 0, peakIndex = 0;
  for (let k = 0; k < frames; k++) {
    let a = 0, b = 0;
    for (let n = 0; n < block; n++) {
      const value = samples[k*block+n];
      peak = Math.max(peak,Math.abs(value));
      total += value*value;
      a += value * sine[n];
      b += value * cosine[n];
    }
    energy[k] = (a*a+b*b)*2/block;
    if (energy[k] > maximum) {
      maximum = energy[k];
      peakIndex = k;
    }
  }
  if (peak < 64 || peak >= 32767 || !maximum) throw Error("BAD_LEVEL");
  let sum = 0, moment = 0;
  for (let k = Math.max(0,peakIndex-13); k <= Math.min(frames-1,peakIndex+13); k++) {
    sum += energy[k];
    moment += (k+0.5)*energy[k];
  }
  if (sum < total * 0.9) throw Error("NON_ISOLATED_PULSE");
  const center = moment/sum;
  let error = 0;
  for (let k = 0; k < frames; k++) {
    const distance = Math.abs(k+0.5-center);
    const expected = distance < 12.5 ? Math.cos(Math.PI*distance/25)**4 : 0;
    error += (energy[k]/maximum-expected)**2;
  }
  if (error > 0.2) throw Error("WRONG_PULSE");
  return {ms:center*10, energy:sum};
}

export function measureMarker({left,right,rate}) {
  const l = measureSide(left,rate), r = measureSide(right,rate);
  const gap = r.ms-l.ms;
  const offset = Math.round(Math.abs(gap)-1000);
  if (Math.abs(offset)>100) throw Error("TIMING_OUT_OF_RANGE");
  return {swapped:gap<0, offset:offset || 0, relativeDb:10*Math.log10(r.energy/l.energy)};
}

// A dual-mono file per output avoids losing a channel on stereo speakers.
export function encodeSide(samples, rate) {
  const buffer = new ArrayBuffer(44 + samples.length * 4), view = new DataView(buffer);
  const tag = (i, text) => new Uint8Array(buffer, i, 4).set(new TextEncoder().encode(text));
  tag(0, "RIFF");
  view.setUint32(4, buffer.byteLength-8, true);
  tag(8, "WAVE");
  tag(12, "fmt ");
  view.setUint32(16, 16, true);
  view.setUint16(20, 1, true);
  view.setUint16(22, 2, true);
  view.setUint32(24, rate, true);
  view.setUint32(28, rate * 4, true);
  view.setUint16(32, 4, true);
  view.setUint16(34, 16, true);
  tag(36, "data");
  view.setUint32(40, samples.length*4, true);
  samples.forEach((v, i) => {
    view.setInt16(44 + 4*i, v, true);
    view.setInt16(46 + 4*i, v, true);
  });
  return buffer;
}
// A single clock is essential. Two media players started in succession
// cannot establish synchronisation. Either ending terminates the entire run.
export function preview(ctx, {rate, left, right}, finished) {
  const sources = [];
  let ended = false;
  function stop(reason = "stop") {
    if (ended) return;
    ended = true;
    for (const source of sources) {
      source.onended = null;
      try { source.stop(); } catch { /* not started */ }
      source.disconnect();
    }
    void ctx.close().catch(() => {});
    finished(reason);
  }
  try {
    // Test the configured Web Audio mix, not physical hardware capacity.
    // Asking WebKit for maxChannelCount can crash its headless audio process.
    const channels = ctx.destination.channelCount;
    if (left.length !== right.length || !left.length || !Number.isInteger(channels) || channels < 2)
      throw Error("TWO_OUTPUTS_REQUIRED");
    const merger = ctx.createChannelMerger(2);
    const gain = ctx.createGain();
    gain.gain.value = 0.035;
    merger.connect(gain);
    gain.connect(ctx.destination);
    const start = ctx.currentTime + 0.1;
    const end = start + left.length / rate;
    for (const [channel, data] of [left, right].entries()) {
      const buffer = ctx.createBuffer(1, data.length, rate);
      const output = buffer.getChannelData(0);
      for (let i = 0; i < data.length; i++) output[i] = data[i] / 32768;
      const source = ctx.createBufferSource();
      sources.push(source);
      source.buffer = buffer;
      source.connect(merger, 0, channel);
      source.onended = () => stop(ctx.currentTime + 0.02 < end ? "lost" : "finished");
    }
    if (ctx.currentTime >= start) throw Error("LATE_START");
    for (const source of sources) source.start(start);
    ctx.onstatechange = () => { if (ctx.state !== "running") stop("lost"); };
    void ctx.resume().catch(() => stop("lost"));
    return stop;
  } catch (error) {
    stop("lost");
    throw error;
  }
}
