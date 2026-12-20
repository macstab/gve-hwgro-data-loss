/* rsc_send.c - bulk sender over plain Linux TCP.
 *
 *   rsc_send <port> <seconds> [chunk_bytes]
 *
 * Accepts connections on <port>; for each one (a forked child) it writes a
 * continuous byte stream for <seconds> while reading and discarding whatever
 * the peer sends. Every write uses MSG_MORE, so the kernel sets PSH only when
 * it must (forced push, or a write that runs out of send buffer). Stream byte
 * at offset i is (i % 251), so the receiver can verify content.
 * Prints "sent <bytes> recv <bytes>" per connection.
 */
#define _GNU_SOURCE
#include <errno.h>
#include <netinet/in.h>
#include <netinet/tcp.h>
#include <poll.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>

#define PAT 251

static double now(void)
{
	struct timespec ts;
	clock_gettime(CLOCK_MONOTONIC, &ts);
	return ts.tv_sec + ts.tv_nsec / 1e9;
}

static void die(const char *what)
{
	perror(what);
	exit(1);
}

static void serve(int fd, double seconds, size_t chunk)
{
	char *pat = malloc(chunk + PAT), in[65536];
	unsigned long long sent = 0, got = 0;
	double end = now() + seconds;
	int writing = 1;

	if (!pat)
		die("malloc");
	for (size_t i = 0; i < chunk + PAT; i++)
		pat[i] = (char)(i % PAT);

	while (1) {
		struct pollfd p = { fd, POLLIN | (writing ? POLLOUT : 0), 0 };
		if (poll(&p, 1, 100) < 0 && errno != EINTR)
			die("poll");
		if (p.revents & (POLLIN | POLLHUP | POLLERR)) {
			ssize_t n = recv(fd, in, sizeof in, MSG_DONTWAIT);
			if (n == 0)
				break; /* peer closed: done */
			if (n < 0 && errno != EAGAIN && errno != EINTR)
				die("recv");
			if (n > 0)
				got += n;
		}
		if (writing && (p.revents & POLLOUT)) {
			int last = now() >= end;
			int flags = MSG_DONTWAIT | MSG_NOSIGNAL | (last ? 0 : MSG_MORE);
			ssize_t n = send(fd, pat + sent % PAT, last ? 1 : chunk, flags);
			if (n < 0 && errno != EAGAIN && errno != EINTR)
				die("send");
			if (n > 0)
				sent += n;
			if (last && n > 0) {
				shutdown(fd, SHUT_WR);
				writing = 0;
			}
		}
	}
	printf("sent %llu recv %llu\n", sent, got);
	fflush(stdout);
}

int main(int argc, char **argv)
{
	if (argc < 3) {
		fprintf(stderr, "usage: %s <port> <seconds> [chunk_bytes]\n", argv[0]);
		return 2;
	}
	int port = atoi(argv[1]);
	double seconds = atof(argv[2]);
	size_t chunk = argc > 3 ? (size_t)atol(argv[3]) : 65536;
	int one = 1, ls = socket(AF_INET, SOCK_STREAM, 0);
	struct sockaddr_in a = { .sin_family = AF_INET, .sin_port = htons(port) };

	if (ls < 0)
		die("socket");
	setsockopt(ls, SOL_SOCKET, SO_REUSEADDR, &one, sizeof one);
	if (bind(ls, (struct sockaddr *)&a, sizeof a) || listen(ls, 64))
		die("bind/listen");
	signal(SIGCHLD, SIG_IGN);
	fprintf(stderr, "listening on %d\n", port);
	while (1) {
		int fd = accept(ls, NULL, NULL);
		if (fd < 0) {
			if (errno == EINTR)
				continue;
			die("accept");
		}
		if (fork() == 0) {
			close(ls);
			serve(fd, seconds, chunk);
			_exit(0);
		}
		close(fd);
	}
}
