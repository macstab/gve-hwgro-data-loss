/* rsc_recv.c - receiver and request generator over plain Linux TCP.
 *
 *   rsc_recv <sender_ip> <port> <connections> <request_interval_us>
 *
 * Opens <connections> connections (one forked child each). Each child reads
 * the sender's stream until EOF, checks every byte against the pattern
 * (offset % 251), and meanwhile writes a 32-byte request every
 * <request_interval_us> microseconds (TCP_NODELAY), so the sender's ACK
 * number and window change while it is in the middle of a long run of
 * full-size segments. Prints "recv <bytes> req <n> bad <bytes>" per connection.
 */
#define _GNU_SOURCE
#include <arpa/inet.h>
#include <errno.h>
#include <netinet/in.h>
#include <netinet/tcp.h>
#include <poll.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>

#define PAT 251
#define BUF (1 << 20)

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

static void run(const char *ip, int port, double interval)
{
	static char buf[BUF], pat[BUF + PAT], req[32];
	unsigned long long got = 0, reqs = 0, bad = 0;
	struct sockaddr_in a = { .sin_family = AF_INET, .sin_port = htons(port) };
	int one = 1, fd = socket(AF_INET, SOCK_STREAM, 0);

	for (size_t i = 0; i < sizeof pat; i++)
		pat[i] = (char)(i % PAT);
	memset(req, 'r', sizeof req);
	if (fd < 0 || inet_pton(AF_INET, ip, &a.sin_addr) != 1)
		die("socket/address");
	if (connect(fd, (struct sockaddr *)&a, sizeof a))
		die("connect");
	setsockopt(fd, IPPROTO_TCP, TCP_NODELAY, &one, sizeof one);

	double next = now();
	int sending = 1;
	while (1) {
		int ms = sending ? (int)((next - now()) * 1e3) : 100;
		struct pollfd p = { fd, POLLIN, 0 };
		if (poll(&p, 1, ms < 0 ? 0 : ms) < 0 && errno != EINTR)
			die("poll");
		if (p.revents & (POLLIN | POLLHUP | POLLERR)) {
			ssize_t n = recv(fd, buf, sizeof buf, MSG_DONTWAIT);
			if (n == 0)
				break; /* sender finished */
			if (n < 0 && errno != EAGAIN && errno != EINTR)
				die("recv");
			if (n > 0) {
				if (memcmp(buf, pat + got % PAT, n))
					for (ssize_t i = 0; i < n; i++)
						bad += buf[i] != pat[(got + i) % PAT];
				got += n;
			}
		}
		if (sending && now() >= next) {
			ssize_t n = send(fd, req, sizeof req, MSG_DONTWAIT | MSG_NOSIGNAL);
			if (n < 0 && errno != EAGAIN && errno != EINTR)
				sending = 0; /* sender already gone */
			if (n > 0)
				reqs++;
			next += interval;
			if (next < now())
				next = now() + interval;
		}
	}
	printf("recv %llu req %llu bad %llu\n", got, reqs, bad);
	fflush(stdout);
	close(fd);
}

int main(int argc, char **argv)
{
	if (argc < 5) {
		fprintf(stderr, "usage: %s <sender_ip> <port> <connections> <request_interval_us>\n", argv[0]);
		return 2;
	}
	int conns = atoi(argv[3]);
	double interval = atof(argv[4]) / 1e6;

	for (int i = 0; i < conns; i++)
		if (fork() == 0) {
			run(argv[1], atoi(argv[2]), interval);
			_exit(0);
		}
	while (wait(NULL) > 0)
		;
	return 0;
}
