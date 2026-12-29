# Multi-stage build for Dutching analyzer
FROM python:3.11-slim as builder

WORKDIR /app

# Install build dependencies
RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential \
    && rm -rf /var/lib/apt/lists/*

# Copy requirements and install Python dependencies
COPY requirements.txt .
RUN pip install --user --no-cache-dir -r requirements.txt

# Final stage
FROM python:3.11-slim

WORKDIR /app

# Install runtime dependencies only
RUN apt-get update && apt-get install -y --no-install-recommends \
    tzdata \
    && rm -rf /var/lib/apt/lists/*

# Set timezone to Europe/Oslo
ENV TZ=Europe/Oslo

# Copy Python dependencies from builder
COPY --from=builder /root/.local /root/.local

# Set PATH to use pip installed packages
ENV PATH=/root/.local/bin:$PATH

# Copy application code
COPY . .

# Create data directory for databases
RUN mkdir -p /app/data

# Set volume mount point for persistent data
VOLUME ["/app/data"]

# Health check
HEALTHCHECK --interval=30s --timeout=10s --start-period=5s --retries=3 \
    CMD python -c "import sys; sys.exit(0)" || exit 1

# Default command - show help
CMD ["python", "main.py", "--help"]
