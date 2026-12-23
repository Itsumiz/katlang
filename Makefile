# Kat developer shortcuts
.PHONY: test check fmt examples install bench gate
test:
	python3 -m unittest discover -s tests -v
check:
	for f in examples/*.kat; do python3 katc.py check $$f || exit 1; done
fmt:
	for f in examples/*.kat; do python3 katc.py fmt $$f --write || exit 1; done
examples: check
	python3 katc.py run examples/hello.kat
install:
	./install.sh
bench:
	python3 bench/bench.py
# One gate (Master Directive v2): unit + compile-fail + adversarial
# + ASan/UBSan + TSan + -Wall -Wextra -Werror C99 + docs.
# Sanitizer coverage lives in test_adversarial (ASan/UBSan churn,
# defer, examples) and test_errors_mutex (TSan stress via setarch).
gate:
	python3 docs/check-docs.py
	$(MAKE) check
	python3 -m unittest tests.test_adversarial tests.test_errors_mutex tests.test_syntax_evolution tests.test_round3 -v
	python3 -m unittest discover -s tests
	@echo "GATE OK"
