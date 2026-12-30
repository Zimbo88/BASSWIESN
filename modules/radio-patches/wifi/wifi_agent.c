/* Private SCM recovery experiment, not an 802.11 driver or a production fix.
 * Only loopback CLI. No SSIDs, keys, account data or arbitrary commands logged.
 * Profile-manager cycling is opt-in, one-shot, and never inferred from HTTP
 * playback failures. A separate process attempts cleanup if the worker exits.
 */
#define _GNU_SOURCE
#include <arpa/inet.h>
#include <ctype.h>
#include <errno.h>
#include <fcntl.h>
#include <poll.h>
#include <signal.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/types.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>

#define CAP 16384
#ifdef BW_WIFI_FIXTURE
#include <sys/un.h>
#define MARKER "recovery-used"
#define STOP_REQUEST "stop-request"
#else
#define MARKER "/mnt/nv/basswiesn-wifi-v2/recovery-used"
#define STOP_REQUEST "/mnt/nv/basswiesn-wifi-v2/stop-request"
#endif

#if defined(BW_WIFI_FIXTURE) && !defined(BW_WIFI_FULL_TIMING)
#define GRACE 250
#define MAX_SAMPLE_MS 500
#define INTERVAL 40
#define LEASE 4800
#define RECOVERY 900
#define CYCLE_GAP 30
#else
#define GRACE 120000
#define MAX_SAMPLE_MS 30000
#define INTERVAL 5000
#define LEASE 600000
#define RECOVERY 90000
#define CYCLE_GAP 1000
#endif

static volatile sig_atomic_t stopping;
static int stop_requested(void) {
    struct stat st;
    /* Any object at this controlled path stops the experiment, even malformed. */
    return stopping || lstat(STOP_REQUEST, &st) == 0 || errno != ENOENT;
}
static void stop_signal(int n) {
    (void)n;
    stopping = 1;
}
static int64_t ms(void) {
    struct timespec t;
    if (clock_gettime(CLOCK_MONOTONIC, &t))
        _exit(90);
    return (int64_t)t.tv_sec * 1000 + t.tv_nsec / 1000000;
}
static void nap(int n) {
    struct timespec t = {n / 1000, (n % 1000) * 1000000L};
    while (nanosleep(&t, &t) && errno == EINTR && !stopping) {
    }
}
static void event(const char *s) {
    printf("%lld %s\n", (long long)ms(), s);
    fflush(stdout);
}
static int ready(int fd, short flags, int64_t end) {
    struct pollfd p = {fd, flags, 0};
    int n;
    do {
        int64_t left = end - ms();
        if (left <= 0)
            return 0;
        n = poll(&p, 1, (int)left);
    } while (n < 0 && errno == EINTR);
    return n > 0 && (p.revents & flags) && !(p.revents & (POLLERR | POLLNVAL));
}
static int connect_cli(void) {
#ifdef BW_WIFI_FIXTURE
    struct sockaddr_un a = {.sun_family = AF_UNIX, .sun_path = "cli.sock"};
    int fd = socket(AF_UNIX, SOCK_STREAM | SOCK_NONBLOCK | SOCK_CLOEXEC, 0);
    if (fd < 0)
        return -1;
#else
    int fd = socket(AF_INET, SOCK_STREAM | SOCK_NONBLOCK | SOCK_CLOEXEC, 0);
    if (fd < 0)
        return -1;
    struct sockaddr_in a = {0};
    a.sin_family = AF_INET;
    a.sin_port = htons(17000);
    a.sin_addr.s_addr = htonl(INADDR_LOOPBACK);

#endif
    int n = connect(fd, (struct sockaddr *)&a, sizeof a);
    if (n && errno != EINPROGRESS) {
        close(fd);
        return -1;
    }
    int error = 0;
    socklen_t len = sizeof error;
    if (!ready(fd, POLLOUT, ms() + 1500) || getsockopt(fd, SOL_SOCKET, SO_ERROR, &error, &len) ||
        error) {
        close(fd);
        return -1;
    }
    return fd;
}
static int send_all(int fd, const char *s) {
    size_t pos = 0, len = strlen(s);
    int64_t end = ms() + 1500;
    while (pos < len) {
        if (!ready(fd, POLLOUT, end))
            return 0;
        ssize_t n = send(fd, s + pos, len - pos, MSG_NOSIGNAL);
        if (n > 0)
            pos += (size_t)n;
        else if (n == 0 || (errno != EAGAIN && errno != EINTR))
            return 0;
    }
    return 1;
}
static int probing;
static int exchange(int fd, const char *command, const char *completion, char *out) {
    /* The vendor protocol has no request IDs. Drain old input, serialize queries,
     * and reject duplicate frames. This cannot prove cross-client exclusivity. */
    char drop[1024];
    size_t drained = 0;
    int64_t end = ms() + 200;
    while (ready(fd, POLLIN, ms() + 10)) {
        ssize_t n = recv(fd, drop, sizeof drop, 0);
        if (n <= 0 || ms() > end || (drained += (size_t)n) > CAP)
            return 0;
    }
    char line[128];
    if (snprintf(line, sizeof line, "%s\r\n", command) >= (int)sizeof line || !send_all(fd, line))
        return 0;
    size_t used = 0;
    out[0] = 0;
#if defined(BW_WIFI_FIXTURE) && !defined(BW_WIFI_FULL_TIMING)
    end = ms() + 300;
#else
    end = ms() + (probing ? 5000 : 2000);
#endif
    while (ms() < end && used < CAP - 1) {
        if (!ready(fd, POLLIN, end)) {
            if (probing)
                event(!used                         ? "CLI_NO_REPLY"
                      : strstr(out, "<BCO OUTPUT ") ? "CLI_INCOMPLETE_OR_OTHER_FRAME"
                      : strstr(out, "->OK")         ? "CLI_ACK_WITHOUT_FRAME"
                                                    : "CLI_UNQUALIFIED_REPLY");
            return 0;
        }
        ssize_t n = recv(fd, out + used, CAP - 1 - used, 0);
        if (n < 0 && (errno == EAGAIN || errno == EINTR))
            continue;
        if (n <= 0)
            return 0;
        /* Embedded NUL makes textual evidence ambiguous. */
        if (memchr(out + used, 0, (size_t)n))
            return 0;
        used += (size_t)n;
        out[used] = 0;
        int requires_prompt = !strcmp(completion, "->OK") || !strncmp(command, "airplay async", 13);
        size_t tail = used;
        while (tail && isspace((unsigned char)out[tail - 1]))
            tail--;
        int prompt_complete = tail >= 2 && !memcmp(out + tail - 2, "->", 2);
        if (strstr(out, completion) && (!requires_prompt || prompt_complete)) {
            /* Collect a prompt / immediate duplicate without waiting for unrelated
             * continuous async output. Parsing, not OK, establishes the result. */
            if (!ready(fd, POLLIN, ms() + 15))
                return 1;
        }
    }
    return 0;
}
static int unique_text(const char *s, const char *needle) {
    const char *p = strstr(s, needle);
    if (!p || strstr(p + strlen(needle), needle))
        return 0;
    if (p != s && p[-1] != '\r' && p[-1] != '\n' && p[-1] != '>')
        return 0;
    char c = p[strlen(needle)];
    return !c || c == '\r' || c == '\n';
}
/* A valid token embedded in an error or another unsolicited answer is
 * not a readback. The CLI may place its prompt/ACK on either side. */
static int envelope(const char *p, const char *end) {
    while (p < end) {
        if (isspace((unsigned char)*p)) {
            p++;
        } else if (end - p >= 2 && !memcmp(p, "->", 2)) {
            p += 2;
            if (end - p >= 2 && !memcmp(p, "OK", 2))
                p += 2;
        } else {
            return 0;
        }
    }
    return 1;
}
static int framed(const char *s, const char *tag, char *out, size_t cap) {
    char open[128], close_tag[128];
    if (snprintf(open, sizeof open, "<BCO OUTPUT %s>", tag) >= (int)sizeof open)
        return 0;
    if (snprintf(close_tag, sizeof close_tag, "</BCO OUTPUT %s>", tag) >= (int)sizeof close_tag)
        return 0;
    const char *p = strstr(s, open);
    if (!p || !envelope(s, p))
        return 0;
    p += strlen(open);
    const char *end = strstr(p, close_tag);
    if (!end || !envelope(end + strlen(close_tag), s + strlen(s)))
        return 0;
    while (p < end && isspace((unsigned char)*p))
        p++;
    while (end > p && isspace((unsigned char)end[-1]))
        end--;
    size_t n = (size_t)(end - p);
    if (!n || n >= cap)
        return 0;
    for (size_t i = 0; i < n; i++)
        if (!isalnum((unsigned char)p[i]) && p[i] != '_')
            return 0;
    memcpy(out, p, n);
    out[n] = 0;
    return 1;
}
static int pdo_number(const char *s, int *value) {
    /* Confirmed numeric PDO framing: ->2\r\n->OK\r\n-> . Other forms
     * (including textual booleans for the unqualified setup PDO) fail closed. */
    const char *p = s;
    while (isspace((unsigned char)*p))
        p++;
    /* A delayed empty prompt from the preceding asynchronous frame is harmless;
     * a second numeric value, error or arbitrary text remains forbidden. */
    while (!strncmp(p, "->->", 4))
        p += 2;
    if (strncmp(p, "->", 2))
        return 0;
    p += 2;
    while (*p == ' ')
        p++;
    if (!isdigit((unsigned char)*p))
        return 0;
    int v = *p++ - '0';
    if (isdigit((unsigned char)*p))
        return 0;
    while (isspace((unsigned char)*p))
        p++;
    if (strncmp(p, "->OK", 4))
        return 0;
    p += 4;
    while (isspace((unsigned char)*p))
        p++;
    if (strncmp(p, "->", 2))
        return 0;
    p += 2;
    while (isspace((unsigned char)*p))
        p++;
    if (*p)
        return 0;
    *value = v;
    return 1;
}
static int query(int fd, const char *command, const char *tag, char *out, size_t cap) {
    char buffer[CAP], end[128];
    snprintf(end, sizeof end, "</BCO OUTPUT %s>", tag);
    return exchange(fd, command, end, buffer) && framed(buffer, tag, out, cap);
}
static int getpdo(int fd, const char *command, int *n) {
    char buffer[CAP];
    return exchange(fd, command, "->OK", buffer) && pdo_number(buffer, n);
}
static int async_state(int fd) {
    char b[CAP];
    if (!exchange(fd, "airplay async", "airplay async is ", b))
        return -1;
    int on = unique_text(b, "airplay async is on"), off = unique_text(b, "airplay async is off");
    if (on == off)
        return -1;
    return on;
}
static int set_async(int fd, int enabled) {
    char b[CAP];
    const char *msg = enabled ? "Enabling airplay async" : "Disabling airplay async";
    return exchange(fd, enabled ? "airplay async on" : "airplay async off", msg, b) &&
           unique_text(b, msg) && async_state(fd) == enabled;
}
static int manager_command(int fd, int enable) {
    char b[CAP];
    if (!exchange(fd, enable ? "airplay enable profile manager" : "airplay disable profile manager",
                  "->OK", b))
        return 0;
    const char *p = b;
    while (!strncmp(p, "->->", 4))
        p += 2;
    if (strncmp(p, "->OK", 4))
        return 0;
    p += 4;
    while (isspace((unsigned char)*p))
        p++;
    if (strncmp(p, "->", 2))
        return 0;
    p += 2;
    while (isspace((unsigned char)*p))
        p++;
    return !*p; /* Acknowledgement ONLY; not link success. */
}
struct sample {
    char state[80], type[80], ip[80];
    int profiles, setup, connection;
};
static int sample(int fd, struct sample *s) {
    int valid = 1;
    char count[16] = {0};
    memset(s, 0, sizeof *s);
/* A probe may inventory remaining fields after a failed query, never
 * derive a recovery decision from such a partial snapshot. */
#define REQUIRE_EVIDENCE(test, code)                                                               \
    do {                                                                                           \
        if (stop_requested())                                                                      \
            return 0;                                                                              \
        int64_t start = ms();                                                                      \
        if (!(test)) {                                                                             \
            event(code);                                                                           \
            valid = 0;                                                                             \
            if (!probing)                                                                          \
                return 0;                                                                          \
        }                                                                                          \
        if (probing) {                                                                             \
            printf("%lld FIELD_MS %lld\n", (long long)ms(), (long long)(ms() - start));            \
            fflush(stdout);                                                                        \
        }                                                                                          \
    } while (0)
    REQUIRE_EVIDENCE(query(fd, "airplay get connection state", "Network Connnection State",
                           s->state, sizeof s->state),
                     "EVIDENCE_CONNECTION_STATE_INVALID");
    REQUIRE_EVIDENCE(query(fd, "airplay get connection type", "Network Connnection Type", s->type,
                           sizeof s->type),
                     "EVIDENCE_CONNECTION_TYPE_INVALID");
    REQUIRE_EVIDENCE(query(fd, "airplay get ip status", "IP Address Status", s->ip, sizeof s->ip),
                     "EVIDENCE_IP_STATUS_INVALID");
    REQUIRE_EVIDENCE(
        query(fd, "airplay get profile count", "Wifi Profile Count", count, sizeof count),
        "EVIDENCE_PROFILE_COUNT_INVALID");
    REQUIRE_EVIDENCE(getpdo(fd, "getpdo WiFiSetupActive", &s->setup), "EVIDENCE_SETUP_PDO_INVALID");
    REQUIRE_EVIDENCE(getpdo(fd, "getpdo NetworkConnectionType", &s->connection),
                     "EVIDENCE_CONNECTION_PDO_INVALID");
#undef REQUIRE_EVIDENCE
    if (probing && !valid && !stop_requested()) {
        /* One positive control observed on SCM. RSSI is diagnostic only;
         * it cannot replace a missing link, setup or profile response. */
        char rssi[80];
        event(query(fd, "airplay get rssi level", "RSSI Band", rssi, sizeof rssi)
                  ? "RSSI_FRAME_PRESENT_LINK_UNKNOWN"
                  : "RSSI_FRAME_UNAVAILABLE");
    }
    if (!valid || strlen(count) != 1 || count[0] < '0' || count[0] > '4' || s->setup > 1 ||
        s->connection > 2)
        return 0;
    s->profiles = count[0] - '0';
    return 1;
}
static int linked(const struct sample *s) {
    return !strcmp(s->state, "NETWORK_CONNECTED_STATE") && !strcmp(s->type, "WIFI_CONNECTION") &&
           (!strcmp(s->ip, "DHCP_IP_ADDRESS_ASSIGNED") ||
            !strcmp(s->ip, "STATIC_IP_ADDRESS_ASSIGNED")) &&
           s->setup == 0 && s->connection == 2 && s->profiles > 0;
}
static int eligible(const struct sample *s) {
    return !strcmp(s->state, "NETWORK_DISCONNECTED_STATE") &&
           (!strcmp(s->type, "NO_CONNECTION") || !strcmp(s->type, "WIFI_CONNECTION")) &&
           (!strcmp(s->ip, "NO_IP_ADDRESS_ASSIGNED") || !strcmp(s->ip, "SSID_NOT_FOUND")) &&
           s->setup == 0 && s->connection == 2 && s->profiles > 0;
}
static int consume_attempt(void) {
    int f = open(MARKER, O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW | O_CLOEXEC, 0600);
    if (f < 0)
        return 0;
    const char b[] = "ONE_PROFILE_MANAGER_CYCLE_CONSUMED\n";
    int ok = write(f, b, sizeof b - 1) == (ssize_t)sizeof b - 1 && fsync(f) == 0;
    if (close(f))
        ok = 0;
    int dir = open(".", O_CLOEXEC | O_DIRECTORY | O_RDONLY);
    if (dir < 0)
        return 0;
    if (fsync(dir))
        ok = 0;
    close(dir);
    return ok;
}
static int cleanup(int dirty) {
    int fd = connect_cli();
    if (fd < 0) {
        event("CLEANUP_UNAVAILABLE_MANUAL_REQUIRED");
        return 0;
    }
    int ok = 1;
    if (dirty) {
        /* Idempotent enable attempt after ambiguous/lost response. Never a second
         * disable, radio reset, preset write or process restart. */
        ok = manager_command(fd, 1);
        event(ok ? "GUARD_ENABLE_ACK_LINK_UNVERIFIED" : "GUARD_ENABLE_UNCONFIRMED");
    }
    if (!set_async(fd, 0))
        ok = 0;
    close(fd);
    event(ok ? "ASYNC_RESTORED_OFF" : "CLEANUP_UNCONFIRMED_MANUAL_REQUIRED");
    return ok;
}
static void guardian(int pipefd) {
    signal(SIGINT, SIG_IGN);
    signal(SIGTERM, SIG_IGN);
    stopping = 0;
    int dirty = 0;
    int64_t end = ms() + LEASE + 30000;
    while (ms() < end) {
        struct pollfd p = {pipefd, POLLIN | POLLHUP, 0};
        int n = poll(&p, 1, 250);
        if (n < 0 && errno == EINTR)
            continue;
        if (n < 0)
            break;
        if (n > 0) {
            char c;
            ssize_t got = read(pipefd, &c, 1);
            if (got <= 0)
                break;
            if (c == 'D')
                dirty = 1;
            else if (c == 'R')
                dirty = 0;
            else if (c == 'Q')
                break;
        }
    }
    close(pipefd);
    _exit(cleanup(dirty) ? 0 : 21);
}
static int selftest(void) {
    char b[80];
    int n = -1;
    if (!framed("<BCO OUTPUT X>\r\nWIFI_CONNECTION\r\n</BCO OUTPUT X>", "X", b, sizeof b) ||
        strcmp(b, "WIFI_CONNECTION"))
        return 1;
    const char *bad[] = {"<BCO OUTPUT X>on", "<BCO OUTPUT X>a b</BCO OUTPUT X>",
                         "<BCO OUTPUT X>a</BCO OUTPUT X><BCO OUTPUT X>b</BCO OUTPUT X>",
                         "<BCO OUTPUT X>a</BCO OUTPUT X></BCO OUTPUT X>"};
    for (size_t i = 0; i < sizeof bad / sizeof bad[0]; i++)
        if (framed(bad[i], "X", b, sizeof b))
            return 2;
    if (!pdo_number("->2\r\n->OK\r\n->", &n) || n != 2)
        return 3;
    if (unique_text("airplay async is offline\n", "airplay async is off"))
        return 10;
    if (!pdo_number("->0\n->OK\n->", &n) || n)
        return 13;
    if (pdo_number("->The PDO name does not exist\n->OK\n->", &n))
        return 14;
    const char *badpdo[] = {"->OK",           "->20\n->OK",      "->-1\n->OK",
                            "->0\n->OK\n->1", "->0\n->OK\n->OK", "value 0"};
    for (size_t i = 0; i < sizeof badpdo / sizeof badpdo[0]; i++)
        if (pdo_number(badpdo[i], &n))
            return 4;
    struct sample s = {
        "NETWORK_CONNECTED_STATE", "WIFI_CONNECTION", "DHCP_IP_ADDRESS_ASSIGNED", 1, 0, 2};
    if (!linked(&s) || eligible(&s))
        return 5;
    strcpy(s.state, "NETWORK_DISCONNECTED_STATE");
    strcpy(s.type, "NO_CONNECTION");
    strcpy(s.ip, "SSID_NOT_FOUND");
    if (!eligible(&s) || linked(&s))
        return 6;
    s.setup = 1;
    if (eligible(&s))
        return 7;
    s.setup = 0;
    s.connection = 1;
    if (eligible(&s))
        return 8;
    s.connection = 2;
    const char *never[] = {"AUTHENTICATION_FAILED", "AUTHENTICATION_TIMEOUT",
                           "INCORRECT_SECURITY_SETTINGS", "AUTO_IP_ADDRESS_ASSIGNED"};
    for (size_t i = 0; i < sizeof never / sizeof never[0]; i++) {
        strcpy(s.ip, never[i]);
        if (eligible(&s))
            return 9;
    }
    strcpy(s.ip, "SSID_NOT_FOUND");
    const char *states[] = {"NETWORK_CONNECTING_STATE", "NETWORK_RECONNECTING_STATE",
                            "NETWORK_WIFI_OFF_STATE",   "NETWORK_NO_PROFILE_STATE",
                            "NETWORK_ERROR_STATE",      "NETWORK_DONUT_CANCELING_STATE",
                            "NETWORK_WIRED_STATE",      "UNKNOWN"};
    for (size_t i = 0; i < sizeof states / sizeof states[0]; i++) {
        strcpy(s.state, states[i]);
        if (eligible(&s))
            return 11;
    }
    char huge[256];
    memset(huge, 'A', sizeof huge);
    huge[sizeof huge - 1] = 0;
    if (framed(huge, "X", b, sizeof b))
        return 12;
    event("PARSER_AND_POLICY_SELFTEST_PASS_NO_SOCKETS");
    return 0;
}

#ifndef BW_WIFI_FIXTURE
/* No implicit target, radio discovery, or arbitrary CLI host. A privately
 * bound controller must revalidate local identity and the approved trial. */
static int local_gate(const char *stage) {
    struct stat st;
    if (geteuid() != 0 || lstat(".", &st) || st.st_uid || (st.st_mode & 0777) != 0700 ||
        lstat("control.sh", &st) || st.st_uid || !S_ISREG(st.st_mode) || (st.st_mode & 0022))
        return 0;
    char parent[32];
    snprintf(parent, sizeof parent, "%ld", (long)getppid());
    pid_t pid = fork();
    if (pid < 0)
        return 0;
    if (!pid) {
        char *env[] = {"PATH=/usr/bin:/bin", NULL};
        execle("/bin/sh", "sh", "./control.sh", "gate", stage, parent, (char *)NULL, env);
        _exit(127);
    }
    int status;
    while (waitpid(pid, &status, 0) < 0)
        if (errno != EINTR)
            return 0;
    return WIFEXITED(status) && WEXITSTATUS(status) == 0;
}
#endif

static int run(int fd, int guard_fd, int recover) {
    const int64_t deadline = ms() + LEASE;
    int first = 1, attempts = 0, confirmations = 0, samples = 0;
    int have_baseline = 0;
    int64_t lost_at = 0, last = 0, verify_until = 0, confirmed_at = 0;
    int profiles = 0;
    if (!set_async(fd, 1)) {
        event("ASYNC_ENABLE_UNCONFIRMED");
        return 6;
    }
    while (!stop_requested() && ms() < deadline) {
        struct sample s;
        int64_t started = ms();
        int complete = sample(fd, &s);
        int64_t now = ms();
        /* Cancellation may arrive during the last PDO. Individual replies
         * can also be timely while the combined snapshot is already stale. */
        if (!complete || stop_requested() || now >= deadline || now - started > MAX_SAMPLE_MS) {
            event(attempts ? "POST_WRITE_READBACK_UNKNOWN"
                           : "UNKNOWN_INCOMPLETE_EVIDENCE_NO_ACTION");
            return 7;
        }
        int good = linked(&s), bad = eligible(&s);
        if (probing || first || good || bad)
            event(good  ? "WIFI_LINK_READBACK_CONNECTED"
                  : bad ? "WIFI_DISCONNECTED_CANDIDATE"
                        : "STATE_INELIGIBLE_NO_ACTION");
        if (probing)
            return good ? 0 : 8;
        if (first) {
            if (!good) {
                event("HEALTHY_BASELINE_REQUIRED");
                return 8;
            }
            profiles = s.profiles;
            first = 0;
        }
        if (s.profiles != profiles || s.setup || s.connection != 2) {
            event("NETWORK_POLICY_CHANGED_STOP");
            return 9;
        }
        if (attempts) {
            if (now >= verify_until)
                break;
            if (confirmations && now - confirmed_at > INTERVAL + MAX_SAMPLE_MS)
                confirmations = 0;
            confirmations = good ? confirmations + 1 : 0;
            confirmed_at = now;
            if (confirmations >= 2 && !stop_requested()) {
                event("LINK_RECOVERED_PLAYBACK_NOT_VERIFIED");
                return 0;
            }
        } else if (!bad || !have_baseline) {
            if (lost_at && good)
                event("NATIVE_REJOIN_NO_ACTION");
            have_baseline = good;
            if (!good)
                event("STATE_INELIGIBLE_NO_ACTION");
            lost_at = 0;
            samples = 0;
        } else {
            /* No extrapolation across suspend, missing observations or a slow CLI. */
            if (!lost_at || now - last > INTERVAL + MAX_SAMPLE_MS) {
                lost_at = now;
                samples = 0;
            }
            last = now;
            samples++;
            if (recover && samples >= 3 && now - lost_at >= GRACE) {
#ifndef BW_WIFI_FIXTURE
                if (stop_requested() || ms() + RECOVERY >= deadline || !local_gate("precommit")) {
                    event("LOCAL_PRECONDITION_FAILED");
                    return 9;
                }
#endif
                struct sample again;
                if (!sample(fd, &again) || !eligible(&again) || again.profiles != profiles ||
                    stop_requested() || ms() + RECOVERY >= deadline || ms() - now > MAX_SAMPLE_MS) {
                    event("PRECONDITION_CHANGED_NO_ACTION");
                    return 9;
                }
                if (!consume_attempt()) {
                    event("ATTEMPT_ALREADY_USED_OR_LEDGER_FAILED");
                    return 10;
                }
                /* Flash sync can block. An expired observation cannot authorize
                 * a cycle, and the durable one-shot marker stays consumed. */
                int64_t dispatch = ms();
                if (stop_requested() || dispatch + RECOVERY >= deadline ||
                    dispatch - now > MAX_SAMPLE_MS) {
                    event("PRECONDITION_CHANGED_NO_ACTION");
                    return 9;
                }
                if (write(guard_fd, "D", 1) != 1)
                    return 11;
                event("PROFILE_MANAGER_CYCLE_STARTED");
                attempts = 1;
                int ack = manager_command(fd, 0);
                nap(CYCLE_GAP);
                /* An ACK arriving late on this CLI could otherwise be
                 * mistaken for the enable ACK. Leave the guardian armed;
                 * it compensates over a fresh connection after we close. */
                if (!ack) {
                    event("DISABLE_UNCONFIRMED_GUARD_REQUIRED");
                    return 12;
                }
                int enabled = manager_command(fd, 1);
                if (enabled && write(guard_fd, "R", 1) != 1)
                    enabled = 0;
                if (!enabled) {
                    event("WRITE_UNCONFIRMED_STOP_NO_RETRY");
                    return 12;
                }
                event("COMMAND_ACKNOWLEDGED_LINK_PENDING");
                verify_until = ms() + RECOVERY;
            }
        }
        nap(INTERVAL);
    }
    if (attempts) {
        event(stop_requested() ? "INTERRUPTED_LINK_UNCONFIRMED"
                               : "RECOVERY_TIMEOUT_NO_SECOND_CYCLE");
        return 13;
    }
    event("TRIAL_ENDED_NO_RECOVERY_WRITE");
    return recover ? 15 : 0;
}
int main(int argc, char **argv) {
    if (argc == 2 && !strcmp(argv[1], "--selftest"))
        return selftest();
    int recover = argc == 2 && !strcmp(argv[1], "--recover-once"),
        probe = argc == 2 && !strcmp(argv[1], "--probe");
    if (!recover && !probe && !(argc == 2 && !strcmp(argv[1], "--observe")))
        return 2;
    probing = probe;
#ifndef BW_WIFI_FIXTURE
    if (chdir("/mnt/nv/basswiesn-wifi-v2") || !local_gate(argv[1]))
        return 14;
#endif
    if (stop_requested())
        return 9;
    signal(SIGTERM, stop_signal);
    signal(SIGINT, stop_signal);
    signal(SIGPIPE, SIG_IGN);
    int fd = connect_cli();
    if (fd < 0) {
        event("CLI_UNAVAILABLE_NO_ACTION");
        return 3;
    }
    /* Never take ownership of an existing async diagnostic session. */
    if (async_state(fd) != 0) {
        event("ASYNC_BUSY_OR_UNKNOWN_NO_ACTION");
        close(fd);
        return 4;
    }
    int pipefd[2];
    if (pipe2(pipefd, O_CLOEXEC)) {
        close(fd);
        return 5;
    }
    pid_t guard = fork();
    if (guard < 0) {
        close(fd);
        close(pipefd[0]);
        close(pipefd[1]);
        return 5;
    }
    if (guard == 0) {
        close(fd);
        close(pipefd[1]);
        guardian(pipefd[0]);
    }
    close(pipefd[0]);
    int result = run(fd, pipefd[1], recover);
    close(fd);
    close(pipefd[1]);
    int status = 0;
    while (waitpid(guard, &status, 0) < 0)
        if (errno != EINTR) {
            status = -1;
            break;
        }
    if (status == -1 || !WIFEXITED(status) || WEXITSTATUS(status) != 0)
        return 20;
    return result;
}
