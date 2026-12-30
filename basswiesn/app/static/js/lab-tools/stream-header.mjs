// Inspect the framing only, in the browser. Do not upload audio or derive a
// codec from a URL suffix. An MP3 frame bitrate is not the average of a VBR file.
const ID3_HEADER = 10;
const FLAC_HEADER = 42; // "fLaC", block header and STREAMINFO

function frameLocation(header, total) {
  if (header[0] !== 73 || header[1] !== 68 || header[2] !== 51) {
    return {offset:0, footer:null, available:total};
  }
  const version = header[3], flags = header[5];
  if (header.length < ID3_HEADER || version < 2 || version > 4 || header[4] === 255) return null;
  const reserved = version === 2 ? 0x3f : version === 3 ? 0x1f : 0x0f;
  const encoded = header.subarray(6,10);
  if ((flags & reserved) || encoded.some(v => v >= 128)) return null;
  // The synchsafe tag size excludes the header and optional v2.4 footer.
  const size = encoded.reduce((a,v) => a*128 + v, 0);
  if (size < (version === 2 ? 7 : 11)) return null; // at least one non-empty tag frame
  const offset = ID3_HEADER + size;
  const footer = flags & 0x10 ? header.subarray(3,10) : null;
  const available = total - offset - (footer ? ID3_HEADER : 0);
  return available < 4 ? null : {offset, footer, available};
}

export async function audioFileHeader(file) {
  if (!Number.isSafeInteger(file?.size) || file.size < 4) return null;
  const read = async (start, length) =>
    new Uint8Array(await file.slice(start, start + length).arrayBuffer());
  const length = Math.min(file.size, ID3_HEADER);
  const first = await read(0, length);
  if (first.length !== length) return null;
  const location = frameLocation(first, file.size);
  if (!location) return null;
  const {offset, footer, available} = location;
  if (!offset && first[0] !== 102) return parseFrame(first, location);
  // Seek past artwork; a tag's declared size never controls how much we read.
  const count = Math.min(available, FLAC_HEADER) + (footer ? ID3_HEADER : 0);
  const prefix = await read(offset, count);
  return prefix.length === count ? parseFrame(prefix, location) : null;
}

export function audioHeader(raw) {
  if (!(raw instanceof Uint8Array) || raw.length < 4) return null;
  const location = frameLocation(raw, raw.length);
  return location ? parseFrame(raw.subarray(location.offset), location) : null;
}

function parseFrame(frame, {footer, available}) {
  if (footer) {
    if (frame[0] !== 51 || frame[1] !== 68 || frame[2] !== 73 ||
      !footer.every((v,i) => frame[3+i] === v)) return null;
    frame = frame.subarray(ID3_HEADER);
  }
  const [a,b,c,d] = frame;
  if (a === 102 && b === 76 && c === 97 && d === 67) {
    if (frame.length < 42 || (frame[4] & 127) !== 0 || frame[5] || frame[6] || frame[7] !== 34) return null;
    const hz = frame[18]*4096 + frame[19]*16 + (frame[20] >> 4);
    if (!hz || hz > 1048575) return null;
    return {codec:"FLAC", sample_rate_hz:hz, bitrate_kbps:null};
  }
  if (a !== 255 || (b & 0xe0) !== 0xe0 || frame.length < 7) return null;
  if ((b & 0xf6) === 0xf0) {
    const hz = [96000,88200,64000,48000,44100,32000,24000,22050,16000,12000,11025,8000,7350][(c>>2)&15];
    const length = ((d&3)<<11) + (frame[4]<<3) + (frame[5]>>5);
    if (!hz || length <= (b & 1 ? 7 : 9) || length > available) return null;
    return {codec:"AAC (ADTS)", sample_rate_hz:hz, bitrate_kbps:null};
  }
  const version = (b >> 3) & 3;
  if (version === 1 || ((b >> 1) & 3) !== 1 || (d & 3) === 2) return null;
  const kbps = (version === 3 ? [0,32,40,48,56,64,80,96,112,128,160,192,224,256,320]
    : [0,8,16,24,32,40,48,56,64,80,96,112,128,144,160])[c >> 4];
  const hz = [44100,48000,32000][(c>>2)&3] / (version===3 ? 1 : version===2 ? 2 : 4);
  if (!kbps || !hz || available < Math.floor((version===3 ? 144000 : 72000)*kbps/hz) + ((c>>1)&1)) return null;
  return {codec:"MP3", bitrate_kbps:kbps, sample_rate_hz:hz};
}
