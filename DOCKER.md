# Docker Setup Guide for Dutching Analyzer

## Overview
The Dutching Analyzer is a Norwegian Tipping odds arbitrage analyzer packaged as a Docker container for easy deployment.

## Quick Start

### Prerequisites
- Docker Engine 20.10+
- Docker Compose 1.29+
- API tokens (see Configuration section)

### 1. Clone and Navigate to Project
```bash
cd /path/to/Dutching
```

### 2. Configure Environment
Copy the example environment file and fill in your API tokens:
```bash
cp .env.example .env
# Edit .env with your actual API tokens
```

Required environment variables:
- `FOOTBALL_DATA_TOKEN`: Get from https://www.football-data.org/client/register
- `API_SPORTS_TOKEN`: Get from https://www.api-football.com/ (optional backup)

### 3. Build Docker Image
```bash
docker build -t dutching-analyzer:latest .
```

Or use Docker Compose (builds automatically):
```bash
docker-compose up --build
```

## Usage

### Running with Docker Compose
```bash
# Start all services (analyzer + dashboard)
docker-compose up -d

# View logs
docker-compose logs -f

# Stop services
docker-compose down
```

### Running Commands in Docker

#### Analyze Today's Events
```bash
docker run --rm \
  --env-file .env \
  -v dutching_data:/app/data \
  dutching-analyzer:latest \
  python main.py
```

#### Analyze Specific Date
```bash
docker run --rm \
  --env-file .env \
  -v dutching_data:/app/data \
  dutching-analyzer:latest \
  python main.py --date 2025-03-15
```

#### Save Results to Database
```bash
docker run --rm \
  --env-file .env \
  -v dutching_data:/app/data \
  dutching-analyzer:latest \
  python main.py --save-db /app/data/dutching.db
```

#### Run Dashboard
```bash
docker run -d \
  --name dutching-dashboard \
  --env-file .env \
  -v dutching_data:/app/data \
  -p 5001:5001 \
  dutching-analyzer:latest \
  python dashboard/app.py --db /app/data/dutching.db --host 0.0.0.0 --port 5001
```

### Dashboard Access
After starting the dashboard container, access it at:
- http://localhost:5001

## Persistent Data

Data is stored in a Docker volume named `dutching_data`:
- Database: `/app/data/dutching.db`
- Logs: `/app/data/logs/`

To view volume contents:
```bash
docker volume inspect dutching_data
```

To mount volume locally for backup:
```bash
docker run --rm -v dutching_data:/data -v $(pwd):/backup \
  alpine cp -r /data /backup/dutching_backup
```

## Running Tests in Docker

### Run All Tests
```bash
docker run --rm \
  -v $(pwd):/app \
  dutching-analyzer:latest \
  pytest tests/ -v
```

### Run Tests with Coverage
```bash
docker run --rm \
  -v $(pwd):/app \
  dutching-analyzer:latest \
  pytest tests/ -v --cov=. --cov-report=term-missing
```

### Run Specific Test Module
```bash
docker run --rm \
  -v $(pwd):/app \
  dutching-analyzer:latest \
  pytest tests/test_dutch_math.py -v
```

## Logging

Container logs are available via Docker:
```bash
# Recent logs
docker logs dutching-analyzer

# Follow logs in real-time
docker logs -f dutching-analyzer

# Last 100 lines
docker logs --tail 100 dutching-analyzer
```

## Troubleshooting

### API Token Errors
```
Error: FOOTBALL_DATA_TOKEN not found
```
Solution: Ensure `.env` file is in project root and contains valid tokens.

### Port Already in Use
```
Error: Bind for 0.0.0.0:5001 failed: port is already allocated
```
Solution: Change port in `docker-compose.yml` or stop existing container:
```bash
docker-compose down
# or use different port
docker run -p 5002:5001 dutching-analyzer:latest
```

### Database Permission Errors
```
Error: Cannot write to /app/data/
```
Solution: Ensure volume permissions are correct:
```bash
docker volume rm dutching_data  # Remove and recreate if corrupted
docker-compose up --build
```

### Container Exits Immediately
```bash
# Check container logs for error details
docker logs <container_id>

# Run with interactive terminal for debugging
docker run -it dutching-analyzer:latest /bin/bash
```

## Performance Tuning

### Memory Limits
By default, containers use system resources. To limit memory in `docker-compose.yml`:
```yaml
services:
  dutching:
    deploy:
      resources:
        limits:
          memory: 1G
        reservations:
          memory: 512M
```

### CPU Limits
```yaml
deploy:
  resources:
    limits:
      cpus: '1.5'
```

## Networking

The Docker Compose setup uses a custom bridge network `dutching_network`:
- `dutching` service: Can be accessed as `dutching:5001`
- `dashboard` service: Exposed on `localhost:5001`

To expose additional services, add ports to `docker-compose.yml`.

## Development Workflow

### Mount Source Code for Live Editing
```bash
docker run -it \
  -v $(pwd):/app \
  --env-file .env \
  dutching-analyzer:latest \
  python main.py
```

### Install Additional Packages
```bash
docker run -it dutching-analyzer:latest pip install <package_name>
```

For permanent changes, add to `requirements.txt` and rebuild:
```bash
echo "new-package==1.0.0" >> requirements.txt
docker build -t dutching-analyzer:latest .
```

## CI/CD Integration

This project includes GitHub Actions CI/CD pipeline (`.github/workflows/ci.yml`):

- **Trigger**: Push to `main` or `develop` branches, or pull requests
- **Tests**: Runs pytest on Python 3.10, 3.11, 3.12
- **Build**: Builds Docker image and pushes to GitHub Container Registry
- **Security**: Runs Trivy vulnerability scanning

See `.github/workflows/ci.yml` for full pipeline configuration.

## Production Deployment

For production:
1. Use specific version tags instead of `latest`
2. Configure environment variables securely (use secrets manager)
3. Set resource limits
4. Enable health checks (already configured in Dockerfile)
5. Use persistent volumes for data backup
6. Consider using Docker Swarm or Kubernetes for orchestration

## Cleanup

### Remove All Containers and Volumes
```bash
docker-compose down -v
```

### Remove Image
```bash
docker rmi dutching-analyzer:latest
```

### Remove All Dangling Images
```bash
docker image prune -a
```

## Additional Resources

- [Docker Documentation](https://docs.docker.com/)
- [Docker Compose Documentation](https://docs.docker.com/compose/)
- [Football Data API](https://www.football-data.org/documentation/api)
- [API-Sports Documentation](https://www.api-football.com/)
