CC = clang
CFLAGS = -std=c17 -Wall -Wextra -Wpedantic -Werror -O2 -g
CPPFLAGS = -D_POSIX_C_SOURCE=200809L

.PHONY: all test clean test-live compare-live test-lab coding-live
all: seed

SOURCES = src/main.c src/loop.c src/model.c src/versions.c src/metrics.c src/context.c src/http.c src/json.c
HEADERS = src/loop.h src/model.h src/versions.h src/metrics.h src/context.h src/http.h src/json.h

seed: $(SOURCES) $(HEADERS)
	$(CC) $(CPPFLAGS) $(CFLAGS) $(SOURCES) $(LDFLAGS) -lssl -lcrypto -o $@

build/test-loop: tests/loop.c src/loop.c src/loop.h
	mkdir -p build
	$(CC) $(CPPFLAGS) $(CFLAGS) -Isrc tests/loop.c src/loop.c $(LDFLAGS) -o $@

build/test-protocol: tests/protocol.c src/http.c src/json.c src/http.h src/json.h
	mkdir -p build
	$(CC) $(CPPFLAGS) $(CFLAGS) -Isrc tests/protocol.c src/http.c src/json.c $(LDFLAGS) -lssl -lcrypto -o $@

build/test-model: tests/model.c src/model.c src/versions.c src/metrics.c src/context.c src/json.c $(HEADERS)
	mkdir -p build
	$(CC) $(CPPFLAGS) $(CFLAGS) -Isrc tests/model.c src/model.c src/versions.c src/metrics.c src/context.c src/json.c $(LDFLAGS) -lcrypto -o $@

build/test-context: tests/context.c src/model.c src/versions.c src/metrics.c src/context.c src/json.c $(HEADERS)
	mkdir -p build
	$(CC) $(CPPFLAGS) $(CFLAGS) -Isrc tests/context.c src/model.c src/versions.c src/metrics.c src/context.c src/json.c $(LDFLAGS) -lcrypto -o $@

build/seed-lab: tests/lab.c $(filter-out src/main.c,$(SOURCES)) $(HEADERS)
	mkdir -p build
	$(CC) $(CPPFLAGS) $(CFLAGS) -Isrc tests/lab.c $(filter-out src/main.c,$(SOURCES)) $(LDFLAGS) -lssl -lcrypto -o $@

test: seed build/test-loop build/test-protocol build/test-model build/test-context
	./build/test-loop
	./build/test-protocol
	./build/test-model
	./build/test-context
	sh tests/metrics.sh
	sh tests/manual.sh

test-live: seed
	sh tests/live.sh

compare-live: seed
	bash tests/compare.sh linear reset evidence evidence reset linear

test-lab: build/seed-lab
	bash tests/coding.sh offline
	bash tests/warehouse-offline.sh
	if test -d build/warehouse-public; then bash tests/warehouse-quick-test.sh; fi

coding-live: build/seed-lab
	bash tests/coding.sh linear evidence reset

.PHONY: versions-live
versions-live: build/seed-lab
	bash tests/versions-live.sh

.PHONY: warehouse-pair-live
warehouse-pair-live: build/seed-lab
	printf '%s\n' linear notebook | xargs -P2 -n1 bash tests/warehouse.sh

clean:
	rm -f seed build/test-loop build/test-protocol build/test-model build/test-context build/seed-lab

.PHONY: trials-offline trials-live elevator-offline elevator-live
trials-offline: build/seed-lab
	python3 -B tests/trials.py offline

trials-live: build/seed-lab
	python3 -B tests/trials.py linear latest delta tiered focus prefetch guard tree

elevator-offline:
	python3 -B tests/elevator.py offline

elevator-live: build/seed-lab
	python3 -B tests/elevator.py live

.PHONY: state-offline state-live
state-offline: build/test-context
	./build/test-context
	python3 -B tests/state.py offline

state-live: build/seed-lab
	python3 -B tests/state.py live

.PHONY: brief-offline brief-live
build/test-brief: tests/lab.c tests/brief_mock.c $(filter-out src/main.c src/http.c,$(SOURCES)) $(HEADERS)
	mkdir -p build
	$(CC) $(CPPFLAGS) $(CFLAGS) -Isrc $(filter %.c,$^) $(LDFLAGS) -lcrypto -o $@

brief-offline: build/test-brief
	python3 -B tests/brief.py offline

brief-live: build/seed-lab
	python3 -B tests/brief.py live

.PHONY: bugs-check bugs-live
bugs-check: build/test-brief
	python3 -B tests/bugs.py check

bugs-live: build/seed-lab
	python3 -B tests/bugs.py live

.PHONY: diagnostics-offline diagnostics-live
diagnostics-offline:
	python3 -B tests/diagnostics.py offline

diagnostics-live: build/seed-lab
	python3 -B tests/diagnostics.py live

.PHONY: queries-offline queries-live
queries-offline:
	python3 -B tests/query_trials.py offline

queries-live: build/seed-lab
	python3 -B tests/query_trials.py live

.PHONY: poly-setup poly-test
poly-setup:
	python3 -B tests/poly-fetch.py

poly-test:
	python3 -B tests/poly.py ts cpp go js rs c java py

.PHONY: history-setup history-test history-check
history-setup:
	python3 -B tests/history.py setup

history-test:
	python3 -B tests/history.py

history-check:
	python3 -B tests/history.py check

.PHONY: repair-live
repair-live: build/seed-lab
	python3 -B tests/repair.py live

.PHONY: freehand-check freehand-live
freehand-check:
	python3 -B tests/freehand.py check

freehand-live:
	python3 -B tests/freehand.py live

.PHONY: freehand-paper
freehand-paper:
	python3 -B tests/freehand.py paper

.PHONY: description-live
description-live:
	python3 -B tests/description.py

.PHONY: description-check
description-check:
	python3 -B tests/description_report.py

.PHONY: retention-live retention-check
retention-live:
	python3 -B tests/description.py retention

retention-check:
	python3 -B tests/retention_check.py

.PHONY: retention-report
retention-report:
	python3 -B tests/description_report.py --retention

.PHONY: goals-check goals-live
goals-check:
	python3 -B tests/two_goals.py check

goals-live:
	python3 -B tests/two_goals.py live
