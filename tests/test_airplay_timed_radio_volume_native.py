"""Opt-in native BWVL test: local pinned archive + two reviewed input patches.

Set BASSWIESN_PINNED_SHAIRPORT_ARCHIVE to the original 5.6.3 tarball and
BASSWIESN_BWVL_PATCH_DIR to the directory containing the reviewed backend and
relative-volume patches. This compiles the real writer, volume, ownership,
TEARDOWN and mixer callbacks with opaque test types. The sender, RTSP
dispatcher, metadata sink and radio are simulated. No network or Docker needed.
"""

from __future__ import annotations

import hashlib
import importlib
import io
import os
import struct
import subprocess
import tarfile
from pathlib import Path

import pytest

from basswiesn.app.services.airplay_bridge.runtime_contract import SHAIRPORT_COMMIT, SHAIRPORT_SOURCE_SHA256

_NATIVE = Path(__file__).resolve().parents[1] / "modules" / "airplay-bridge" / "native"
_INPUTS = {
    "basswiesn-backend": "8da2aa09bae2a0b63eafdbc2959a8d4062ed284ab290d28c952ec54bcf90b0c3",
    "relative-volume": "93272b15aaccd5818c342c670b541f697ce717c1aa2601c55b59ab4108313f38",
}


@pytest.mark.parametrize("flag, mode", [("true", "buffered"), ("1", "group"), ("1", "mix")])
def test_gain_probe_rejects_unspecified_profiles_before_docker(
    flag: str,
    mode: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.syspath_prepend(str(_NATIVE.parents[2] / "tools"))
    runner = importlib.import_module("ap2_run_timed_audio")
    monkeypatch.setattr(runner, "inspect", lambda *_: pytest.fail("unexpected Docker access"))
    monkeypatch.setenv("BASSWIESN_AP2_FIXTURE_RADIO_VOLUME", flag)
    with pytest.raises(ValueError, match="INVALID_FIXTURE_RADIO_VOLUME"):
        runner.run("unused", Path("unused"), mode, 2)


def _compile(tmp_path: Path, archive: Path, patches: Path) -> Path:
    raw = archive.read_bytes()
    assert hashlib.sha256(raw).hexdigest() == SHAIRPORT_SOURCE_SHA256
    with tarfile.open(fileobj=io.BytesIO(raw)) as tar:
        tar.extractall(tmp_path, filter="data")
    root = tmp_path / f"shairport-sync-{SHAIRPORT_COMMIT}"
    diffs = []
    for name, digest in _INPUTS.items():
        raw = (patches / f"shairport-sync-5.6.3-{name}.patch").read_bytes()
        assert hashlib.sha256(raw).hexdigest() == digest
        diffs.append(raw)
    for name in ("timed-first-title.patch", "timed-radio-volume.patch", "timed-radio-feedback.patch"):
        diffs.append((_NATIVE / name).read_bytes())
    for diff in diffs:
        subprocess.run(["patch", "--batch", "--fuzz=0", "-p1"], input=diff, cwd=root, check=True, timeout=10)
    (root / "libconfig.h").write_text(
        "typedef struct config_t config_t; typedef struct config_setting_t config_setting_t;\n"
    )
    (root / "plist").mkdir()
    (root / "plist/plist.h").write_text("typedef void *plist_t;\n")
    # Keep upstream code out of the repo. Fail if the reviewed callback layout changes.
    player, rtsp = ((root / name).read_text() for name in ("player.c", "rtsp.c"))

    def part(text: str, begin: str, end: str) -> str:
        start = text.index(begin)
        return text[start : text.index(end, start)]

    sections = [
        part((root / "ap2_event_receiver.c").read_text(), "static void bw_feedback_free(", "#endif"),
        part(rtsp, "static int bwcmd_ptp(", "static void bwcmd_clear("),
        part(rtsp, "static void bwvl_reset_connection(", "void handle_teardown_2("),
        part(rtsp, "void handle_teardown_2(", "\n}\n#endif") + "\n}",
        part(rtsp, "int basswiesn_send_owned_volume(", "#ifdef CONFIG_METADATA"),
        part(
            player,
            "static int uses_basswiesn_relative_volume(const rtsp_conn_info *conn) {",
            "void player_volume_without_notification(",
        ),
        part(player, "static inline void process_sample(", "void buffer_get_frame_cleanup_handler("),
        "static void prepare(rtsp_conn_info *conn) {",
        part(player, "int bound = basswiesn_bind_player(conn);", "  } else\n#endif"),
        "}",
    ]
    text = _DRIVER.replace("/* CALLS */", "\n".join(sections))
    binary = root / "volume-fixture"
    subprocess.run(
        [
            "cc",
            "-std=c11",
            "-Wall",
            "-Wextra",
            "-Werror",
            "-Wpedantic",
            "-pthread",
            "-I.",
            "-DCONFIG_BASSWIESN",
            "-DCONFIG_AIRPLAY_2",
            "-DCONFIG_METADATA",
            "-x",
            "c",
            "-",
            "-lm",
            "-o",
            str(binary),
        ],
        input=text.encode(),
        cwd=root,
        check=True,
        timeout=30,
    )
    return binary


@pytest.mark.integration
def test_native_radio_volume(tmp_path: Path) -> None:
    archive = os.getenv("BASSWIESN_PINNED_SHAIRPORT_ARCHIVE")
    patches = os.getenv("BASSWIESN_BWVL_PATCH_DIR")
    if not archive or not patches:
        pytest.skip("optional pinned native source and backend patches not supplied")
    driver = _compile(tmp_path, Path(archive), Path(patches))
    data = subprocess.check_output([str(driver)], cwd=driver.parent, timeout=8)
    # Independent decoder: a change in a C offset cannot silently redefine the wire.
    offset = 0
    updates = []
    while offset < len(data):
        sig, version, epoch, session, seq, anchor, current, size = struct.unpack_from(
            ">4sBQQQiiB", data, offset
        )
        assert (sig, version, size) == (b"BWVL", 1, 7) and epoch > 0
        assert data[offset + 38 : offset + 38 + size] == b"fixture"
        updates.append((session, seq, anchor, current))
        offset += 38 + size
    assert updates == [
        (1, 2, -6_000_000, -21_000_000),
        (1, 3, -6_000_000, -144_000_000),
        (1, 4, -6_000_000, -4_125_000),
        (1, 6, -6_000_000, -9_000_000),
        (2, 1, -144_000_000, -144_000_000),
        (2, 2, -14_000_000, -14_000_000),
        (3, 1, -30_000_000, -30_000_000),
    ]


_DRIVER = r"""
#define _GNU_SOURCE
#include <sys/socket.h>
static ssize_t fixture_send(int, const void *, size_t, int);
#define send fixture_send
#include "audio_basswiesn.c"
#undef send
#include "rtsp.h"
#include <assert.h>
#include <sys/time.h>
#define CONFIG_METADATA_HUB
shairport_cfg config = {.output = &audio_basswiesn};
static rtsp_conn_info a, b;
rtsp_conn_info *principal_conn;
pthread_rwlock_t principal_conn_lock = PTHREAD_RWLOCK_INITIALIZER;

/* Hold an old packet outside the backend mutex while another player starts.
 * The old socket's later write error must not consume the next BEGIN. */
static pthread_mutex_t gate = PTHREAD_MUTEX_INITIALIZER;
static pthread_cond_t changed = PTHREAD_COND_INITIALIZER;
static int intercept, waiting;
static ssize_t fixture_send(int fd, const void *buf, size_t size, int flags) {
  if (size > 8 && ((const uint8_t *)buf)[8] == BW_EVENT_AUDIO) {
    pthread_mutex_lock(&gate);
    if (intercept) {
      waiting = 1;
      pthread_cond_signal(&changed);
      while (intercept) pthread_cond_wait(&changed,&gate);
      pthread_mutex_unlock(&gate);
      errno = EPIPE;
      return -1;
    }
    pthread_mutex_unlock(&gate);
  }
  return send(fd,buf,size,flags);
}

static void player_send_volume_metadata(uint8_t both,double db,double gain,int max,int min,int hw) {
  assert(!both && db <= 0 && !gain && !max && !min && !hw);
}
void basswiesn_commit_command(void *opaque, int bound) { assert(opaque == &a && bound); }
int64_t r64i(void) { abort(); }
static void die(const char *reason) { (void)reason; abort(); }

/* Fake only libplist and the event send; use the real local producer
 * socket, session checks and packet layout from the patched backend. */
static int root, params, type_node, action, values[2], fields, sent, freed;
static double expected;
static plist_t plist_new_dict(void) { return (++root % 2) ? &root : &params; }
static plist_t plist_new_real(double value) {
  assert(value == expected);
  return &values[!!fields];
}
static plist_t plist_new_string(const char *value) {
  if (!strcmp(value, "dvlc")) return &action;
  assert(!strcmp(value, "sendMediaRemoteCommand"));
  return &type_node;
}
static void plist_dict_set_item(plist_t dest, const char *key, plist_t value) {
  if (!strcmp(key, "volume")) {
    if (dest == &params) { assert(value == &values[0]); fields |= 1; }
    else { assert(dest == &root && value == &values[1]); fields |= 2; }
  } else {
    assert(dest == &root);
    if (!strcmp(key, "params")) { assert(value == &params); fields |= 4; }
    else if (!strcmp(key, "type")) { assert(value == &type_node); fields |= 8; }
    else { assert(!strcmp(key, "value") && value == &action); fields |= 16; }
  }
}
static void plist_free(plist_t item) { assert(item == &root); freed++; fields=0; }
static ssize_t ap2_event_port_post_command(rtsp_conn_info *c, plist_t item) {
  assert(c == &a && item == &root && fields == 31);
  assert(!pthread_rwlock_trywrlock(&principal_conn_lock));
  assert(!pthread_rwlock_unlock(&principal_conn_lock));
  ++sent;
  return sent == 2 ? 200 : -1; /* a failed notification must never cause a retry */
}

/* Exercise the upstream dispatcher target, including malformed/nonempty
 * requests. Only mock plist parsing, headers, logging and player threads. */
#undef debug
#define debug(...) ((void)0)
#define debug_log_rtsp_message_conn(...) ((void)0)
static char *msg_get_header(rtsp_message *msg, char *name) {
  assert(!strcmp(name,"Content-Length"));
  return msg->value[0];
}
static int msg_add_header(rtsp_message *msg, char *name, char *value) {
  assert(!strcmp(name,"Connection") && !strcmp(value,"close"));
  ++msg->nheaders;
  return 0;
}
static plist_t plist_from_rtsp_content(rtsp_message *msg) {
  return msg->content && !strcmp(msg->content,"streams") ? &root : NULL;
}
static plist_t plist_dict_get_item(plist_t item, const char *name) {
  assert(item==&root && !strcmp(name,"streams"));
  return &params;
}
static uint32_t plist_dict_get_size(plist_t item) { (void)item; abort(); }
static void bwcmd_clear(rtsp_conn_info *conn) { (void)conn; }
static void activity_monitor_signify_activity(int active) { assert(!active); }
int player_stop(rtsp_conn_info *conn) {
  assert(conn==&a && conn->player_thread);
  conn->player_thread = NULL;
  bw_stop();
  return 0;
}
/* CALLS */

static uint64_t sequence;
static uint8_t owner[16];
static void feedback(int fd) {
  uint8_t record[39] = {'B','W','R','L',1};
  memcpy(record+5,owner,16);
  bw_put_u64(record+21,2);
  struct timespec stamp;
  assert(!clock_gettime(CLOCK_MONOTONIC,&stamp));
  uint64_t now = (uint64_t)stamp.tv_sec * UINT64_C(1000000000) + stamp.tv_nsec;
  record[37] = 12;
  a.event_channel_fd = 7;
  a.ap2_pairing_context.event_cipher_bundle.cipher_ctx = (void *)&a;
  for (int i=0; i<2; ++i) {
    bw_put_u64(record+29,now + (i ? 900000000 : 0));
    assert(send(fd,record,38,0)==38);
    bw_feedback_tick(&a);
  }
  bw_put_u64(record+29,now+600000000);
  for (int i=37; i<=39; i+=2) {
    assert(send(fd,record,i,0)==i);
    bw_feedback_tick(&a);
  }
  int offsets[] = {0, 4, 5, 13, 21, 37};
  for (size_t i=0; i<sizeof(offsets)/sizeof(offsets[0]); ++i) {
    record[offsets[i]] ^= 128;
    assert(send(fd,record,38,0)==38);
    bw_feedback_tick(&a);
    record[offsets[i]] ^= 128;
  }
  assert(!sent && !freed);
  expected = .12;
  assert(send(fd,record,38,0)==38);
  bw_feedback_tick(&b);
  assert(!basswiesn_take_level(&b) && !sent);
  for (int i=0; i<100 && !sent; ++i) { bw_feedback_tick(&a); usleep(1000); }
  assert(sent==1 && freed==1);
  assert(send(fd,record,38,0)==38);
  bw_feedback_tick(&a);
  assert(sent==1 && freed==1);
  record[37]=21;
  expected=.21;
  bw_put_u64(record+29,now+610000000);
  assert(send(fd,record,38,0)==38);
  for (int i=0; i<100 && sent<2; ++i) { bw_feedback_tick(&a); usleep(1000); }
  assert(sent==2 && freed==2);
  uint8_t ack[39];
  assert(recv(fd,ack,sizeof ack,0)==38);
  assert(!memcmp(ack,"BWRA",4) && !memcmp(ack+4,record+4,34));
  basswiesn_accepted_level(&a);
  assert(recv(fd,ack,sizeof ack,MSG_DONTWAIT)<0 && errno==EAGAIN);
}
static void read_event(int fd, int event, int mute) {
  uint8_t bytes[1024], seq[8];
  ssize_t n = recv(fd, bytes, sizeof(bytes), 0);
  assert(n >= 5);
  if (!event) {
    assert(n == 45 && !memcmp(bytes,"BWVL",4) && !memcmp(bytes+5,owner,16));
    assert(fwrite(bytes,1,n,stdout) == (size_t)n);
  } else if (event < 0) {
    assert(!memcmp(bytes,"BWMD",4));
  } else {
    bw_put_u64(seq, ++sequence);
    assert(n >= 81 && !memcmp(bytes,"BWAP",4) && bytes[8] == event && !memcmp(bytes+60,seq,8));
    if (event == BW_EVENT_BEGIN) memcpy(owner,bytes+36,16);
    assert(!memcmp(owner,bytes+36,16));
    if (event == BW_EVENT_AUDIO) {
      assert(n == 81+64);
      for (int i=0; i<64; i++)
        assert(bytes[81+i] == (mute || !(i%2) ? 0 : 64));
    }
  }
}

static void audio(int fd, int muted, int resume) {
  uint8_t pcm[64];
  char *out = (char *)pcm;
  for (int i=0; i<32; ++i)
    process_sample(INT32_C(1073741824), &out, SPS_FORMAT_S16_LE, a.fix_volume, 0, &a);
  assert(out == (char *)pcm + 64 && pcm[1] == 64);
  basswiesn_play_timed(&a,basswiesn_capture_queue(&a),pcm,16,44100,UINT64_MAX);
  if (resume) read_event(fd,BW_EVENT_RESUME,0);
  read_event(fd,BW_EVENT_AUDIO,muted);
}

static void slider(rtsp_conn_info *c, const char *level) {
  assert(player_basswiesn_volume_parameter(level,principal_conn == c,c));
}
static void start(void) {
  assert(!pthread_rwlock_wrlock(&principal_conn_lock));
  principal_conn = &a;
  assert(!pthread_rwlock_unlock(&principal_conn_lock));
  prepare(&a);
  start_basswiesn_relative_volume(&a);
  if (!sequence) {
    static const uint8_t title[] = "mlit\0\0\0\011minm\0\0\0\001T";
    basswiesn_capture_dmap(&a,title,sizeof(title)-1);
    assert(!bw_configure(bw_get_configuration(2,44100,SPS_FORMAT_S16_LE),NULL));
  }
}
static int accept_output(int listener) {
  int fd = accept(listener,NULL,NULL);
  struct timeval timeout = {1,0};
  assert(fd >= 0 && !setsockopt(fd,SOL_SOCKET,SO_RCVTIMEO,&timeout,sizeof timeout));
  read_event(fd,BW_EVENT_BEGIN,0);
  read_event(fd,BW_EVENT_CONFIG,0);
  return fd;
}
static int begin(int listener) {
  start();
  return accept_output(listener);
}
static void check_end(int fd) {
  read_event(fd,BW_EVENT_END,0);
  uint8_t byte;
  assert(recv(fd,&byte,1,0) == 0 && !close(fd));
  assert(!bwvl.generation && !bwvl.sequence && !a.basswiesn_volume.observed);
}
static void finish(int fd) {
  bw_stop();
  bwvl_reset_connection(&a);
  check_end(fd);
}

static void teardown(rtsp_conn_info *conn, char *length, char *body, int close_requested) {
  assert(!conn->stop);
  rtsp_message req = {.value={length}, .content=body, .contentlength=body ? strlen(body) : 0};
  rtsp_message resp = {0};
  handle_teardown_2(conn,&req,&resp);
  assert(resp.respcode==200 && resp.nheaders==(unsigned)close_requested);
  assert(conn->stop==close_requested);
}

static void session_end(int listener) {
  int fd = begin(listener);
  teardown(&b,"0",NULL,0); // remote control only
  teardown(&a,"3","bad",0); // malformed plist, not bodyless
  teardown(&a,"bogus",NULL,0);
  teardown(&a,"7",NULL,0);
  a.type = 130;
  teardown(&a,NULL,NULL,0);
  a.type = 103;
  a.airplay_stream_category = remote_control_stream;
  teardown(&a,NULL,NULL,0);
  a.airplay_stream_category = ptp_stream;
  a.ap2_pairing_context.control_cipher_bundle.is_encrypted = 0;
  teardown(&a,NULL,NULL,0);
  a.ap2_pairing_context.control_cipher_bundle.is_encrypted = 1;
  assert(!pthread_rwlock_wrlock(&principal_conn_lock));
  teardown(&a,NULL,NULL,0);
  principal_conn = &b;
  assert(!pthread_rwlock_unlock(&principal_conn_lock));
  teardown(&a,NULL,NULL,0);
  b.airplay_stream_category = ptp_stream;
  teardown(&b,NULL,NULL,0); // current principal but not the bound player
  assert(!pthread_rwlock_wrlock(&principal_conn_lock));
  principal_conn = &a;
  assert(!pthread_rwlock_unlock(&principal_conn_lock));
  audio(fd,0,0);
  basswiesn_set_playback_rate(&a,0,0,0);
  read_event(fd,BW_EVENT_PAUSE,0);
  teardown(&a,"0",NULL,1);
  uint8_t byte;
  assert(basswiesn_active_player(&a));
  assert(recv(fd,&byte,1,MSG_DONTWAIT)<0 && errno==EAGAIN); // no synthetic END
  finish(fd); // mimic the RTSP cleanup callback
  a.stop = 0;
  teardown(&a,"0",NULL,0);
  fd = begin(listener);
  a.type = 96;
  teardown(&a,NULL,NULL,1); // absent Content-Length, realtime audio
  finish(fd);
  a.type = 103;
  a.stop = 0;
  fd = begin(listener);
  pthread_t player;
  a.player_thread = &player;
  teardown(&a,"7","streams",0); // normal stream-only teardown leaves RTSP open
  check_end(fd);
}

static void producer_fault(int listener) {
  uint8_t byte;
  int fd = begin(listener);
  basswiesn_set_playback_rate(&a,0,0,0);
  read_event(fd,BW_EVENT_PAUSE,0);
  assert(bw_play(NULL,0,0,0,0)==-1);
  assert(recv(fd,&byte,1,0)==0 && !close(fd)); // fault is EOF, not clean END
  bw_stop();
  fd = begin(listener);
  pthread_mutex_lock(&gate);
  intercept = 1;
  uint8_t pcm[64] = {0};
  basswiesn_play_timed(&a,basswiesn_capture_queue(&a),pcm,16,44100,UINT64_MAX);
  while (!waiting) pthread_cond_wait(&changed,&gate);
  ++sequence; // in-flight packet fails, does not arrive
  assert(bw_play(NULL,0,0,0,0)==-1);
  bw_stop();
  start();
  intercept = 0;
  pthread_cond_signal(&changed);
  pthread_mutex_unlock(&gate);
  assert(recv(fd,&byte,1,0)==0 && !close(fd));
  fd = accept_output(listener);
  audio(fd,0,0);
  finish(fd);
}

int main(void) {
  int listener = socket(AF_UNIX,SOCK_SEQPACKET,0);
  struct sockaddr_un path = {.sun_family=AF_UNIX, .sun_path="/proc/self/cwd/fixture.sock"};
  assert(listener >= 0 && !bind(listener,(struct sockaddr *)&path,sizeof path));
  assert(!listen(listener,1));
  char *args[2] = {path.sun_path, "fixture"};
  assert(!bw_init(2,args));
  a.airplay_type = ap_2;
  a.airplay_stream_category = ptp_stream;
  a.type = 103;
  a.ap2_pairing_context.control_cipher_bundle.cipher_ctx = (void *)&a;
  b = a;
  assert(!pthread_mutex_init(&a.volume_control_mutex,NULL));
  assert(!pthread_mutex_init(&b.volume_control_mutex,NULL));
  slider(&a,"-30");
  assert(!a.basswiesn_volume.observed);
  a.ap2_pairing_context.control_cipher_bundle.is_encrypted = 1;
  b.ap2_pairing_context.control_cipher_bundle.is_encrypted = 1;
  b.airplay_stream_category = remote_control_stream;
  slider(&b,"-3");
  assert(!b.basswiesn_volume.observed);
  slider(&a,"-6");
  slider(&a,"-21");
  int fd = begin(listener);
  read_event(fd,-1,0);
  read_event(fd,0,0);
  feedback(fd);
  slider(&a,"-21.0000001");
  slider(&a,"nan");
  slider(&a,"-145");
  slider(&a,"1");
  basswiesn_stage_volume(&b,-6000000,0);
  basswiesn_stage_volume(&a,-7000000,0);
  audio(fd,0,0);
  slider(&a,"-144");
  read_event(fd,0,0);
  audio(fd,1,0);
  basswiesn_set_playback_rate(&a,0,0,0);
  read_event(fd,BW_EVENT_PAUSE,0);
  slider(&a,"-4.125");
  read_event(fd,0,0);
  bw_flush();
  read_event(fd,BW_EVENT_FLUSH,0);
  basswiesn_set_playback_rate(&a,1,1,44100);
  audio(fd,0,1);

  /* Block principal proof, not audio. No stale message; pending PCM silent.
   * Then restore proof without a new slider or PCM to exercise the retry. */
  assert(!pthread_rwlock_wrlock(&principal_conn_lock));
  basswiesn_stage_volume(&a,-6000000,0);
  basswiesn_stage_volume(&a,-6000000,-9000000);
  audio(fd,1,0);
  assert(!pthread_rwlock_unlock(&principal_conn_lock));
  read_event(fd,0,0);
  audio(fd,0,0);
  finish(fd);

  slider(&a,"-144");
  fd = begin(listener);
  read_event(fd,0,0);
  audio(fd,1,0);
  slider(&a,"-14");
  read_event(fd,0,0);
  audio(fd,0,0);
  finish(fd);

  fd = begin(listener);
  audio(fd,0,0);
  slider(&a,"-30");
  read_event(fd,0,0);
  assert(!pthread_rwlock_wrlock(&principal_conn_lock));
  principal_conn = &b;
  assert(!pthread_rwlock_unlock(&principal_conn_lock));
  basswiesn_stage_volume(&a,-30000000,0);
  audio(fd,1,0);
  finish(fd);
  session_end(listener);
  producer_fault(listener);
  bw_deinit();
  assert(!close(listener));
  return 0;
}
"""
