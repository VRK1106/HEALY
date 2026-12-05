PY ?= python
.PHONY: up down build reset test logs eval demo demo-s0 demo-s1 demo-s2 demo-s3 demo-s3-sticky demo-s4 demo-s5 demo-s6 demo-inject
up down build reset test logs eval demo demo-s0 demo-s1 demo-s2 demo-s3 demo-s3-sticky demo-s4 demo-s5 demo-s6 demo-inject:
	$(PY) -m scripts.tasks $@
