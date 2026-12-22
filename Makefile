SHELL := /bin/bash
TF_ROOTS := infrastructure/bootstrap infrastructure/gke

.PHONY: check lint lint-repo lint-docs validate validate-terraform validate-apps \
        render test test-automation test-terraform test-policies test-alerts scorecard

check: lint validate test
lint: lint-repo lint-docs validate-terraform validate-apps
validate: validate-terraform validate-apps
test: test-automation test-terraform test-policies test-alerts scorecard

lint-repo:
	shopt -s nullglob; go run github.com/rhysd/actionlint/cmd/actionlint@v1.7.12 .github/workflows/*.{yml,yaml}
	pipx run zizmor==1.33.1 --offline --config .github/zizmor.yml .github/workflows
	pipx run --spec yamllint==1.38.0 yamllint --strict \
		.github/workflows .github/dependabot.yml .github/zizmor.yml \
		platform policies observability sample tests dashboards
	pipx run --spec shellcheck-py==0.12.0.1 shellcheck \
		infrastructure/bootstrap/configure-github.sh scripts/install_tools.sh
	pipx run ruff==0.17.8 check scripts tests

lint-docs:
	npx --yes --ignore-scripts markdownlint-cli2@0.25.0 \
		'*.md' '.github/*.md' 'docs/**/*.md' 'infrastructure/*/*.md'

validate-terraform:
	@set -e; for root in $(TF_ROOTS); do ( \
		echo "Checking $$root"; cd "$$root"; \
		terraform fmt -check -diff -recursive; \
		terraform fmt -check -diff - < terraform.tfvars.example; \
		if [[ -f backend.tf.example ]]; then terraform fmt -check -diff - < backend.tf.example; fi; \
		terraform init -backend=false -input=false -lockfile=readonly; \
		terraform validate; \
		tflint --init; tflint --recursive; \
	); done

validate-apps:
	pipx run scripts/validate_apps.py

render:
	pipx run scripts/validate_apps.py --output .build/rendered

test-automation:
	PYTHONPATH=scripts python3 -m unittest discover -s tests/automation
	pipx run tests/readiness.py

test-terraform: validate-terraform
	@set -e; for root in $(TF_ROOTS); do terraform -chdir="$$root" test; done

test-policies:
	kyverno test tests/policies --require-tests

test-alerts:
	pipx run scripts/test_alerts.py

scorecard:
	pipx run scripts/scorecard.py
