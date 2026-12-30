# CI/CD Pipeline Documentation

## Overview

The Dutching Analyzer uses GitHub Actions for continuous integration and deployment. The pipeline automates:
- Unit testing across multiple Python versions
- PostgreSQL 17-backed database tests
- Code quality checks
- Docker image building and publishing
- Security scanning
- Coverage reporting

## Pipeline Triggers

The CI/CD pipeline runs automatically on:
- **Push** to `main` or `develop` branches
- **Pull requests** against `main` or `develop` branches
- **Manual trigger** via GitHub Actions UI

## Pipeline Stages

### 1. Test Stage (`test` job)

Runs on: `ubuntu-latest`
Python versions: `3.10`, `3.11`, `3.12`

#### Steps:
1. **Checkout Code**: Clone repository
2. **Set Up Python**: Install specified Python version
3. **Cache Dependencies**: Cache pip packages for faster runs
4. **Install Dependencies**: Install from `requirements.txt`
5. **Start PostgreSQL 17**: Provides an isolated service database for each matrix job
6. **Lint with Flake8**:
   - Strict checks for syntax errors and undefined names
   - Relaxed warnings for style issues
7. **Run Unit Tests with Pytest**:
   - Runs all tests in `tests/` directory
   - Generates coverage reports
   - Uploads to Codecov
8. **Upload Coverage**: Reports code coverage metrics

#### Configuration
- **Timeout**: 10-15 minutes per Python version
- **Python Matrix**: Tests compatibility across 3 versions
- **Cache Key**: Hashed by `requirements.txt` content

### 2. Build Stage (`build` job)

Runs on: `ubuntu-latest`
Depends on: `test` job (only runs if tests pass)

#### Steps:
1. **Checkout Code**: Clone repository
2. **Set Up Docker Buildx**: Enable advanced Docker build features
3. **Log in to Container Registry**: Authenticate to GitHub Container Registry
4. **Extract Metadata**: Generate image tags and labels
5. **Build and Push Docker Image**:
   - Builds multi-platform image (if configured)
   - Pushes only on `main` branch pushes
   - Tags with branch name, version, and SHA

#### Image Registry
- **Registry**: `ghcr.io` (GitHub Container Registry)
- **URL**: `ghcr.io/USERNAME/dutching`
- **Tags**:
  - Branch name (e.g., `main`, `develop`)
  - Semantic version (if tagged, e.g., `v1.0.0`)
  - Commit SHA (short hash)
  - `latest` tag (for main branch only)

#### Authentication
Uses `secrets.GITHUB_TOKEN` (built-in GitHub token):
- Automatically available in all GitHub Actions
- Scoped to current repository
- Automatically expires

### 3. Security Scan Stage (`security-scan` job)

Runs on: `ubuntu-latest`
Independent of other jobs (runs in parallel)

#### Steps:
1. **Checkout Code**: Clone repository
2. **Run Trivy Scanner**: Scans for vulnerabilities in:
   - Dependencies (requirements.txt)
   - Python packages
   - System packages
   - Code issues
3. **Upload to GitHub Security**:
   - Results visible in Security → Code scanning alerts
   - Creates SARIF report for GitHub analysis

#### Trivy Configuration
- **Scan Type**: Filesystem (`fs`)
- **Format**: SARIF (for GitHub integration)
- **Severity Levels Detected**: CRITICAL, HIGH, MEDIUM, LOW

## Test Execution Details

### What Gets Tested
```bash
pytest tests/ -v \
  --cov=. \
  --cov-report=xml \
  --cov-report=html \
  --tb=short
```

- **Target**: All files in `tests/` directory
- **Verbose Output**: Shows each test result
- **Coverage**: Measures code coverage percentage
- **Reports**: XML for Codecov, HTML for local viewing

### Test Results Format

Passes:
```
test_dutch_math.py::TestOCover::test_simple_dutch PASSED
test_models.py::TestSelection::test_selection_creation PASSED
```

Failures:
```
test_db.py::TestDatabaseInitialization::test_init_db_creates_tables FAILED
E   AssertionError: Table 'events' not found
```

### Coverage Thresholds

Current configuration: None enforced (informational only)

To add minimum coverage requirement, edit `.github/workflows/ci.yml`:
```yaml
- name: Check Coverage Threshold
  run: |
    coverage report --fail-under=80  # Fails if coverage < 80%
```

## Code Quality Checks

### Flake8 Linting

**Strict Errors** (stops build):
- `E9*`: Runtime errors (e.g., `NameError`)
- `F63*`: Invalid tuple syntax
- `F7*`: Syntax errors in type annotations
- `F82*`: Undefined names

**Warnings** (exit-zero mode, doesn't fail):
- Complex functions (>10 cyclomatic complexity)
- Long lines (>127 characters)
- Style issues

Exclude patterns:
- `__pycache__/`
- `venv/`
- `.venv/`

## Dependency Caching

The pipeline caches pip packages to speed up runs:
- **Cache Key**: `${{ runner.os }}-pip-${{ hashFiles('requirements.txt') }}`
- **Path**: `~/.cache/pip`
- **Invalidation**: When `requirements.txt` changes
- **Saves ~2-3 minutes per run**

## Artifacts and Reports

### Coverage Reports
- **XML Report**: Uploaded to Codecov
- **HTML Report**: Generated locally for detailed analysis
- **Access**: After pipeline completion in job summary

### Security Scan Reports
- **Location**: GitHub Security → Code scanning alerts
- **Format**: SARIF (standardized format)
- **Retention**: Kept for trend analysis

### Build Artifacts
- **Docker Image**: Stored in GitHub Container Registry
- **Retention**: Until manually deleted
- **Size**: ~150-200 MB (compressed)

## Environment Variables and Secrets

### Available During Tests
- `DATABASE_URL`: The workflow's PostgreSQL 17 service database
- No external API tokens are required by the test suite

### Available During Docker Build
- `GITHUB_TOKEN`: For publishing image
- `IMAGE_NAME`: Repository name

### For Deployment
To add custom secrets:
1. Go to Settings → Secrets and variables → Actions
2. Click "New repository secret"
3. Add secret name and value
4. Reference in workflow: `${{ secrets.SECRET_NAME }}`

## Workflow File Location
`.github/workflows/ci.yml`

## Monitoring Pipeline

### View Pipeline Status
1. Go to repository → Actions tab
2. Click workflow name to see runs
3. Click run number to see details

### View Job Logs
1. Open workflow run
2. Click job name (e.g., "test [3.11]")
3. Expand step to see output

### Get Notifications
Configure in GitHub settings:
- Email on failure
- Pull request comments with status
- Commit status checks

## Local Testing Before Push

To test locally before pushing:

### Run Tests
```powershell
pip install -r requirements.txt
docker compose up -d postgres
docker compose exec postgres createdb -U dutching dutching_test
$env:DATABASE_URL = "postgresql://dutching:change-me-before-running@localhost:5433/dutching_test"
pytest tests/ -v --cov=.
```

### Run Flake8
```bash
flake8 . --count --exit-zero --max-complexity=10
```

### Build Docker Image
```bash
docker build -t dutching-analyzer:test .
```

This catches issues before they hit the CI pipeline.

## Troubleshooting

### Tests Fail on Python 3.12
**Cause**: Deprecated features removed in 3.12
**Solution**: Update code to use 3.12-compatible syntax

### Coverage Report Missing
**Cause**: Test run completed but coverage generation failed
**Solution**: Check pytest configuration in `pytest.ini`

### Docker Build Fails
**Cause**: Missing dependencies or API tokens during build
**Solution**:
- API tokens not needed for build, only at runtime
- Check that all dependencies are in `requirements.txt`

### Flake8 Too Strict
**Cause**: Real issues or false positives
**Solution**:
- Fix legitimate issues
- Add `# noqa` comment to ignore specific lines
- Update configuration in `.flake8` or `setup.cfg`

### Push Blocked by Failed Checks
**Cause**: Branch protection requires passing checks
**Solution**:
1. Fix failing tests locally
2. Push fixes and pipeline will re-run
3. Once passing, can merge to main

## Optimization Tips

### Faster CI Runs
1. **Cache aggressively**: More cache hits = faster runs
2. **Parallel testing**: Matrix strategy runs Python versions in parallel
3. **Selective runs**: Only test changed files (requires configuration)

### Reduced Container Size
- Use `slim` base image (already configured)
- Multi-stage build (already configured)
- Minimal dependencies

### Cost Optimization (GitHub Actions)
- Free tier includes: 2000 minutes/month Ubuntu runners
- Current pipeline: ~20 minutes per run
- Estimate: ~60 runs/month within free limit

## Advanced Configuration

### Conditional Job Execution
Only run security scan on main branch:
```yaml
if: github.ref == 'refs/heads/main'
```

### Slack Notifications
Add to workflow for notifications:
```yaml
- name: Notify Slack
  if: always()
  uses: 8398a7/action-slack@v3
  with:
    status: ${{ job.status }}
    webhook_url: ${{ secrets.SLACK_WEBHOOK }}
```

### Matrix Variations
Test on multiple OS:
```yaml
runs-on: ${{ matrix.os }}
strategy:
  matrix:
    os: [ubuntu-latest, macos-latest]
    python-version: ['3.10', '3.11']
```

## GitHub Container Registry

### Pull Image
```bash
docker pull ghcr.io/USERNAME/dutching:latest
docker pull ghcr.io/USERNAME/dutching:main
docker pull ghcr.io/USERNAME/dutching:v1.0.0
```

### Run Pulled Image
```bash
docker run -e FOOTBALL_DATA_TOKEN=xxx \
  ghcr.io/USERNAME/dutching:latest \
  python main.py
```

### Authentication
```bash
# Login to registry
echo $GITHUB_TOKEN | docker login ghcr.io -u USERNAME --password-stdin

# Then pull or push images
docker push ghcr.io/USERNAME/dutching:tag
```

## Maintenance

### Update Python Versions
1. Edit matrix in `ci.yml`: `python-version: ['3.10', '3.11', '3.12', '3.13']`
2. Test locally first
3. Commit and push

### Update Trivy
Trivy auto-updates in actions, but for local use:
```bash
docker pull aquasec/trivy:latest
trivy fs .
```

### Review Workflow Logs
Periodically review logs for:
- Deprecated warnings
- Slow steps
- Unnecessary steps
- Failed runs patterns
