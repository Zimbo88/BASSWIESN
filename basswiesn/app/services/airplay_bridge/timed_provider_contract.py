"""Clean-room wire contracts for the optional timed AirPlay LAB provider.

Importing this module performs no I/O.  It contains only the independently
reconstructed fields needed by the stock APServer pull boundary and the local
timestamp-aware receiver boundary.  It contains no firmware bytes, keys,
certificates or product identity material.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import IntEnum, IntFlag
import io
import struct
import wave


MAX_ENVELOPE_BYTES = 1_000_000
MAX_INSTANCE_BYTES = 128
MAX_PAYLOAD_BYTES = 262_144
AIRPLAY_AUDIO_MESSAGE_ID = 0
APRT_MAGIC = 0xBEE405BC
APRT_HEADER_BYTES = 30
BWAP_MAGIC = b"BWAP"
BWAP_VERSION = 1
SAMPLE_FORMAT_S16_LE = 1
CONFIRMED_RATE = 44_100
CONFIRMED_CHANNELS = 2
_MAX_PROTOBUF_FIELD_NUMBER = (1 << 29) - 1
_INSTANCE_ID_BYTES = frozenset(
    b"abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789._-"
)


class TimedProviderContractError(ValueError):
    """A bounded clean-room wire contract was violated."""


def encode_varint(value: int) -> bytes:
    if type(value) is not int or value < 0 or value >= 1 << 64:
        raise TimedProviderContractError("invalid varint")
    output = bytearray()
    while value > 0x7F:
        output.append((value & 0x7F) | 0x80)
        value >>= 7
    output.append(value)
    return bytes(output)


def decode_varint(data: bytes, offset: int) -> tuple[int, int]:
    value = 0
    for index in range(10):
        if offset >= len(data):
            break
        byte = data[offset]
        offset += 1
        if index == 9 and byte > 1:
            raise TimedProviderContractError("varint exceeds uint64")
        value |= (byte & 0x7F) << (index * 7)
        if not byte & 0x80:
            return value, offset
    raise TimedProviderContractError("truncated or excessive varint")


def _varint_field(number: int, value: int) -> bytes:
    return encode_varint(number << 3) + encode_varint(value)


def _bytes_field(number: int, value: bytes) -> bytes:
    return encode_varint((number << 3) | 2) + encode_varint(len(value)) + value


def parse_fields(data: bytes) -> dict[int, int | bytes]:
    result: dict[int, int | bytes] = {}
    offset = 0
    while offset < len(data):
        key, offset = decode_varint(data, offset)
        number, wire_type = key >> 3, key & 7
        if (
            number == 0
            or number > _MAX_PROTOBUF_FIELD_NUMBER
            or number in result
        ):
            raise TimedProviderContractError("invalid or duplicate field")
        if wire_type == 0:
            result[number], offset = decode_varint(data, offset)
        elif wire_type == 2:
            size, offset = decode_varint(data, offset)
            end = offset + size
            if end > len(data):
                raise TimedProviderContractError("truncated bytes field")
            result[number] = data[offset:end]
            offset = end
        else:
            raise TimedProviderContractError(f"unsupported wire type {wire_type}")
    return result


def _varint_value(
    fields: dict[int, int | bytes],
    number: int,
    *,
    default: int | None = None,
) -> int:
    value = fields.get(number, default)
    if type(value) is not int:
        raise TimedProviderContractError(
            f"field {number} must use protobuf varint wire type"
        )
    return value


def _bytes_value(
    fields: dict[int, int | bytes],
    number: int,
    *,
    default: bytes | None = None,
) -> bytes:
    value = fields.get(number, default)
    if not isinstance(value, bytes):
        raise TimedProviderContractError(
            f"field {number} must use protobuf bytes wire type"
        )
    return value


def _bounded_unsigned(value: int, bits: int, name: str) -> int:
    if type(value) is not int or not 0 <= value < 1 << bits:
        raise TimedProviderContractError(f"invalid {name}")
    return value


def validate_instance_id(value: str) -> bytes:
    """Return a C-backend-compatible receiver instance identifier."""

    if not isinstance(value, str):
        raise TimedProviderContractError("invalid instance ID")
    try:
        encoded = value.encode("ascii")
    except UnicodeEncodeError as exc:
        raise TimedProviderContractError("non-ASCII instance ID") from exc
    if (
        not encoded
        or len(encoded) > MAX_INSTANCE_BYTES
        or any(character not in _INSTANCE_ID_BYTES for character in encoded)
    ):
        raise TimedProviderContractError("invalid instance ID")
    return encoded


@dataclass(frozen=True)
class BoseEnvelope:
    message_type: int
    message_id: int
    contents: bytes
    sequence: int
    type_name: str
    module_id: int = 0

    def encode(self) -> bytes:
        if type(self.message_type) is not int or self.message_type not in {1, 2, 3}:
            raise TimedProviderContractError("invalid message type")
        if type(self.message_id) is not int or not 0 <= self.message_id <= 0x7FFFFFFF:
            raise TimedProviderContractError("invalid message ID")
        if type(self.sequence) is not int or not 0 <= self.sequence <= 0xFFFFFFFF:
            raise TimedProviderContractError("invalid sequence")
        if type(self.module_id) is not int or not 0 <= self.module_id <= 0xFFFFFFFF:
            raise TimedProviderContractError("invalid module ID")
        if not isinstance(self.contents, bytes):
            raise TimedProviderContractError("invalid envelope contents")
        if not isinstance(self.type_name, str):
            raise TimedProviderContractError("invalid type name")
        try:
            name = self.type_name.encode("ascii")
        except UnicodeEncodeError as exc:
            raise TimedProviderContractError("non-ASCII type name") from exc
        body = b"".join((
            _varint_field(1, self.message_type),
            _varint_field(2, self.module_id),
            _varint_field(3, self.message_id),
            _bytes_field(6, self.contents),
            _varint_field(7, self.sequence),
            _bytes_field(8, name),
        ))
        if len(body) > MAX_ENVELOPE_BYTES:
            raise TimedProviderContractError("excessive envelope")
        return struct.pack(">I", len(body)) + body

    @classmethod
    def decode(cls, frame: bytes) -> "BoseEnvelope":
        if len(frame) < 4:
            raise TimedProviderContractError("missing frame header")
        size = struct.unpack(">I", frame[:4])[0]
        if size > MAX_ENVELOPE_BYTES or size != len(frame) - 4:
            raise TimedProviderContractError("invalid frame size")
        fields = parse_fields(frame[4:])
        if not {1, 2, 3, 6}.issubset(fields):
            raise TimedProviderContractError("missing envelope field")
        message_type = _varint_value(fields, 1)
        module_id = _varint_value(fields, 2)
        message_id = _varint_value(fields, 3)
        contents = _bytes_value(fields, 6)
        sequence = _varint_value(fields, 7, default=0)
        raw_name = _bytes_value(fields, 8, default=b"")
        if message_type not in {1, 2, 3}:
            raise TimedProviderContractError("invalid message type")
        _bounded_unsigned(module_id, 32, "module ID")
        if not 0 <= message_id <= 0x7FFFFFFF:
            raise TimedProviderContractError("invalid message ID")
        _bounded_unsigned(sequence, 32, "sequence")
        try:
            type_name = raw_name.decode("ascii")
        except UnicodeDecodeError as exc:
            raise TimedProviderContractError("invalid type name") from exc
        return cls(
            message_type=message_type,
            module_id=module_id,
            message_id=message_id,
            contents=contents,
            sequence=sequence,
            type_name=type_name,
        )


@dataclass(frozen=True)
class AudioPullRequest:
    byte_count: int
    byte_offset: int | None
    byte_offset_64: int | None
    minimum_byte_count: int
    stream_id: int

    @classmethod
    def decode(cls, contents: bytes) -> "AudioPullRequest":
        fields = parse_fields(contents)
        byte_count = _varint_value(fields, 1, default=0)
        minimum_byte_count = _varint_value(fields, 5, default=0)
        stream_id = _varint_value(fields, 6, default=0)
        byte_offset = _varint_value(fields, 3) if 3 in fields else None
        byte_offset_64 = _varint_value(fields, 4) if 4 in fields else None
        if (
            not 1 <= byte_count <= 1 << 20
            or minimum_byte_count > byte_count
        ):
            raise TimedProviderContractError("invalid requested byte count")
        if byte_offset is not None:
            _bounded_unsigned(byte_offset, 32, "32-bit byte offset")
        if byte_offset_64 is not None:
            _bounded_unsigned(byte_offset_64, 64, "64-bit byte offset")
        _bounded_unsigned(stream_id, 32, "stream ID")
        if (
            byte_offset is not None
            and byte_offset_64 is not None
            and byte_offset != byte_offset_64
        ):
            raise TimedProviderContractError("conflicting pull offsets")
        return cls(
            byte_count,
            byte_offset,
            byte_offset_64,
            minimum_byte_count,
            stream_id,
        )

    def explicit_offset(self) -> int | None:
        return self.byte_offset_64 if self.byte_offset_64 is not None else self.byte_offset


@dataclass(frozen=True)
class AudioPullResponse:
    data: bytes
    byte_offset: int
    byte_offset_64: int
    stream_id: int
    end_of_stream: bool = False
    slave_underflow: bool = False

    def envelope(self, sequence: int) -> bytes:
        if len(self.data) > 1 << 20:
            raise TimedProviderContractError("excessive audio response")
        fields = [
            _bytes_field(5, self.data),
            _varint_field(6, int(self.end_of_stream)),
        ]
        if self.slave_underflow:
            fields.append(_varint_field(9, 1))
        return BoseEnvelope(
            message_type=3,
            message_id=AIRPLAY_AUDIO_MESSAGE_ID,
            contents=b"".join(fields),
            sequence=sequence,
            type_name="AudioServerMsgAcceptAudioData",
        ).encode()


def streaming_wav_header() -> bytes:
    stream = io.BytesIO()
    with wave.open(stream, "wb") as output:
        output.setnchannels(CONFIRMED_CHANNELS)
        output.setsampwidth(2)
        output.setframerate(CONFIRMED_RATE)
        output.setnframes(0)
    header = stream.getvalue()
    if len(header) != 44:
        raise AssertionError("unexpected WAV header size")
    return header


@dataclass(frozen=True)
class AprtPacket:
    timestamp: int
    payload: bytes
    discontinuity: int = 0

    def encode(self) -> bytes:
        if (
            type(self.timestamp) is not int
            or not 0 <= self.timestamp < 1 << 64
            or type(self.discontinuity) is not int
            or self.discontinuity not in {0, 1}
            or not isinstance(self.payload, bytes)
            or len(self.payload) > 1 << 20
        ):
            raise TimedProviderContractError("invalid APRT packet")
        return struct.pack(
            ">IQIHHIHI",
            APRT_MAGIC,
            self.timestamp,
            len(self.payload),
            0,
            self.discontinuity,
            0,
            0,
            CONFIRMED_RATE,
        ) + self.payload

    @classmethod
    def decode(cls, packet: bytes) -> "AprtPacket":
        if len(packet) < APRT_HEADER_BYTES:
            raise TimedProviderContractError("truncated APRT header")
        magic, timestamp, size, frames, discontinuity, device_time, samples, rate = (
            struct.unpack(">IQIHHIHI", packet[:APRT_HEADER_BYTES])
        )
        if (
            magic != APRT_MAGIC
            or len(packet) != APRT_HEADER_BYTES + size
            or frames
            or device_time
            or samples
            or rate != CONFIRMED_RATE
            or discontinuity not in {0, 1}
        ):
            raise TimedProviderContractError("invalid APRT packet")
        return cls(timestamp, packet[APRT_HEADER_BYTES:], discontinuity)


class BackendEvent(IntEnum):
    BEGIN = 1
    CONFIG = 2
    AUDIO = 3
    FLUSH = 4
    END = 5
    PAUSE = 6
    RESUME = 7


class AudioFlags(IntFlag):
    NONE = 0
    TIMED = 1
    SYNTHETIC_UNTIMED = 2


_BWAP_HEADER = struct.Struct(">4sHHBBHHHIIIQQQQQHI")
VOLUME_MAGIC = b"BWVL"
MUTED_MICRODB = -144_000_000
_VOLUME_HEADER = struct.Struct(">4sBQQQiiB")


@dataclass(frozen=True)
class TimedSlider:
    """Sideband observation, never a command to a radio or a BWAP sequence."""

    sequence: int
    anchor_microdb: int
    current_microdb: int

    def __post_init__(self) -> None:
        if (
            type(self.sequence) is not int or not 1 <= self.sequence < 1 << 64
            or any(type(value) is not int or not (value == MUTED_MICRODB or -30_000_000 <= value <= 0)
                   for value in (self.anchor_microdb, self.current_microdb))
            or (self.anchor_microdb == MUTED_MICRODB and self.current_microdb != MUTED_MICRODB)
            or (self.sequence == 1 and self.anchor_microdb != self.current_microdb)
        ):
            raise TimedProviderContractError("invalid volume observation")

    @classmethod
    def decode(cls, packet: bytes, *, instance: str, epoch: int, generation: int) -> TimedSlider:
        if len(packet) < _VOLUME_HEADER.size:
            raise TimedProviderContractError("truncated volume observation")
        kind, version, process, session, seq, anchor, current, size = _VOLUME_HEADER.unpack_from(packet)
        name = packet[_VOLUME_HEADER.size:]
        if (
            (kind, version, process, session) != (VOLUME_MAGIC, 1, epoch, generation)
            or not 1 <= size <= MAX_INSTANCE_BYTES or size != len(name)
            or not _INSTANCE_ID_BYTES.issuperset(name) or name != instance.encode("ascii")
        ):
            raise TimedProviderContractError("unbound volume observation")
        return cls(seq, anchor, current)


STARTUP_TITLE_MAGIC = b"BWMD"
_TITLE_HEADER = struct.Struct(">4sBQQB")


def decode_startup_title(
    packet: bytes, *, instance: str, epoch: int, generation: int,
) -> dict[str, bytes] | None:
    """Optional one-shot title, not a BWAP record, command, or lease.

    Only the receiver backend knows which player owned a complete DMAP
    snapshot during cold preparation. Anonymous FIFO bytes cannot prove it.
    Never include input bytes or parser exceptions in a diagnostic.
    """
    if not _TITLE_HEADER.size <= len(packet) <= _TITLE_HEADER.size + MAX_INSTANCE_BYTES + 4 * 1026:
        return None
    magic, version, process, session, width = _TITLE_HEADER.unpack_from(packet)
    if (magic, version, process, session) != (STARTUP_TITLE_MAGIC, 1, epoch, generation):
        return None
    pos = _TITLE_HEADER.size + width
    if not 0 < width <= MAX_INSTANCE_BYTES or packet[_TITLE_HEADER.size:pos] != validate_instance_id(instance):
        return None
    fields: dict[str, bytes] = {}
    for code in ("minm", "asar", "asal", "asgn"):
        if pos + 2 > len(packet):
            return None
        size = int.from_bytes(packet[pos:pos + 2], "big")
        pos += 2
        if size > 1024 or pos + size > len(packet):
            return None
        if size:
            data = packet[pos:pos + size]
            try:
                data.decode("utf-8", errors="strict")
            except UnicodeDecodeError:
                return None
            fields[code] = data
        pos += size
    return fields if pos == len(packet) and fields else None


@dataclass(frozen=True)
class TimedAudioRecord:
    event: BackendEvent
    instance_id: str
    process_epoch: int
    session_generation: int
    queue_generation: int
    sequence: int
    flags: AudioFlags = AudioFlags.NONE
    sample_rate: int = CONFIRMED_RATE
    channels: int = CONFIRMED_CHANNELS
    sample_format: int = SAMPLE_FORMAT_S16_LE
    frame_count: int = 0
    rtp_timestamp: int = 0
    playtime_monotonic_ns: int = 0
    payload: bytes = b""

    def _instance(self) -> bytes:
        instance = validate_instance_id(self.instance_id)
        if not isinstance(self.event, BackendEvent):
            raise TimedProviderContractError("invalid BWAP event")
        if not isinstance(self.flags, AudioFlags):
            raise TimedProviderContractError("invalid audio flags")
        _bounded_unsigned(self.process_epoch, 64, "process epoch")
        _bounded_unsigned(self.session_generation, 64, "session generation")
        _bounded_unsigned(self.queue_generation, 64, "queue generation")
        _bounded_unsigned(self.sequence, 64, "record sequence")
        _bounded_unsigned(self.frame_count, 32, "frame count")
        _bounded_unsigned(self.rtp_timestamp, 32, "RTP timestamp")
        _bounded_unsigned(self.playtime_monotonic_ns, 64, "playtime")
        if (
            type(self.sample_rate) is not int or self.sample_rate != CONFIRMED_RATE
            or type(self.channels) is not int or self.channels != CONFIRMED_CHANNELS
            or type(self.sample_format) is not int or self.sample_format != SAMPLE_FORMAT_S16_LE
            or not isinstance(self.payload, bytes)
            or len(self.payload) > MAX_PAYLOAD_BYTES
        ):
            raise TimedProviderContractError("unsupported audio contract")
        if self.event == BackendEvent.AUDIO:
            if (
                not self.payload
                or len(self.payload) != self.frame_count * self.channels * 2
                # IntFlag complements mask only *known* bits, so explicitly
                # accept only the two mutually exclusive native timing classes.
                or self.flags not in (AudioFlags.TIMED, AudioFlags.SYNTHETIC_UNTIMED)
            ):
                raise TimedProviderContractError("PCM size or timing class invalid")
        elif self.payload or self.frame_count:
            raise TimedProviderContractError("non-audio event carries PCM")
        elif self.flags != AudioFlags.NONE or self.rtp_timestamp or self.playtime_monotonic_ns:
            raise TimedProviderContractError("non-audio event carries audio timing")
        return instance

    def encode(self) -> bytes:
        instance = self._instance()
        return b"".join((
            _BWAP_HEADER.pack(
                BWAP_MAGIC,
                BWAP_VERSION,
                _BWAP_HEADER.size,
                int(self.event),
                int(self.flags),
                self.sample_format,
                self.channels,
                0,
                self.sample_rate,
                self.frame_count,
                self.rtp_timestamp,
                self.playtime_monotonic_ns,
                self.process_epoch,
                self.session_generation,
                self.queue_generation,
                self.sequence,
                len(instance),
                len(self.payload),
            ),
            instance,
            self.payload,
        ))

    @classmethod
    def decode(cls, packet: bytes) -> "TimedAudioRecord":
        if len(packet) < _BWAP_HEADER.size:
            raise TimedProviderContractError("truncated BWAP record")
        values = _BWAP_HEADER.unpack(packet[:_BWAP_HEADER.size])
        (
            magic, version, header_size, raw_event, raw_flags, sample_format,
            channels, reserved, sample_rate, frame_count, rtp_timestamp,
            playtime, process_epoch, session_generation, queue_generation,
            sequence, instance_size, payload_size,
        ) = values
        expected = _BWAP_HEADER.size + instance_size + payload_size
        if (
            magic != BWAP_MAGIC
            or version != BWAP_VERSION
            or header_size != _BWAP_HEADER.size
            or reserved
            or instance_size > MAX_INSTANCE_BYTES
            or payload_size > MAX_PAYLOAD_BYTES
            or expected != len(packet)
        ):
            raise TimedProviderContractError("invalid BWAP header")
        try:
            record = cls(
                event=BackendEvent(raw_event),
                flags=AudioFlags(raw_flags),
                instance_id=packet[
                    _BWAP_HEADER.size:_BWAP_HEADER.size + instance_size
                ].decode("ascii"),
                sample_format=sample_format,
                channels=channels,
                sample_rate=sample_rate,
                frame_count=frame_count,
                rtp_timestamp=rtp_timestamp,
                playtime_monotonic_ns=playtime,
                process_epoch=process_epoch,
                session_generation=session_generation,
                queue_generation=queue_generation,
                sequence=sequence,
                payload=packet[expected - payload_size:] if payload_size else b"",
            )
        except (ValueError, UnicodeDecodeError) as exc:
            raise TimedProviderContractError("invalid BWAP enum or instance") from exc
        record._instance()
        return record
