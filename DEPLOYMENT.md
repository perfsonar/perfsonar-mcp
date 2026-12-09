# Deployment Guide

## Quick Start

### Local Development (stdio)

For local AI client integration:

```bash
# Install dependencies
pip install -e '.[dev]'

# Set configuration
export PERFSONAR_HOST=perfsonar.example.com

# Run the server
python -m perfsonar_mcp
```

### Local Web Server (SSE/HTTP)

For web-accessible MCP server:

```bash
# Install dependencies
pip install -e '.[dev]'

# Set configuration
export PERFSONAR_HOST=perfsonar.example.com
export PERFSONAR_MCP_AUTH_TOKEN="$(openssl rand -hex 32)"

# Run Streamable HTTP on loopback
fastmcp run src/perfsonar_mcp/fastmcp_server.py --transport http --host 127.0.0.1 --port 8000
```

Connect to `http://127.0.0.1:8000/mcp`, or use `--transport sse` and connect to
`http://127.0.0.1:8000/sse`. Clients must send the token in the `Authorization`
header using the `Bearer` scheme on every request. Missing or invalid credentials return
`401 Unauthorized`. Never send the token over plain HTTP outside localhost or
a trusted backend network; use HTTPS for remote clients.

### Production Web Deployment

For production web deployment, use a process manager like systemd. Set
`PERFSONAR_MCP_AUTH_TOKEN` in `/etc/perfsonar-mcp/web.env` and restrict that file
to root (`chmod 600`). Keep the backend on loopback and use a TLS reverse proxy
for remote access:

```bash
# /etc/systemd/system/perfsonar-mcp-web.service
[Unit]
Description=perfSONAR MCP Web Server
After=network.target

[Service]
Type=simple
User=perfsonar
WorkingDirectory=/opt/perfsonar-mcp
Environment="PERFSONAR_HOST=perfsonar.example.com"
Environment="LOOKUP_SERVICE_URL=https://lookup.perfsonar.net/lookup"
EnvironmentFile=/etc/perfsonar-mcp/web.env
ExecStart=/usr/local/bin/fastmcp run /opt/perfsonar-mcp/src/perfsonar_mcp/fastmcp_server.py --transport http --host 127.0.0.1 --port 8000
Restart=on-failure
RestartSec=5s

[Install]
WantedBy=multi-user.target
```

Enable and start:
```bash
sudo systemctl daemon-reload
sudo systemctl enable perfsonar-mcp-web
sudo systemctl start perfsonar-mcp-web
sudo systemctl status perfsonar-mcp-web
```

### Docker

1. Create a private `.env` file (`chmod 600`), using `openssl rand -hex 32`
   to generate the token. Do not commit the file:
```bash
PERFSONAR_HOST=perfsonar.example.com
LOOKUP_SERVICE_URL=https://lookup.perfsonar.net/lookup
PSCHEDULER_URL=https://perfsonar.example.com/pscheduler
PSCHEDULER_ALLOWED_HOSTS=ps1.example.com,ps2.example.com
PERFSONAR_MCP_AUTH_TOKEN=<generated-token>
```

2. Build and run:
```bash
docker build -t perfsonar-mcp:latest .
docker-compose up -d
```

3. Check logs:
```bash
docker-compose logs -f
```

Compose publishes the `/mcp` endpoint on `127.0.0.1:8000` only. When running
the image without Compose, pass `-e PERFSONAR_MCP_AUTH_TOKEN` from your
environment and publish on loopback with `-p 127.0.0.1:8000:8000`.

### Kubernetes with Helm

#### Prerequisites
- Kubernetes cluster (1.19+)
- Helm 3.x
- kubectl configured

#### Installation

1. **Create namespace:**
```bash
kubectl create namespace perfsonar
```

2. **Create the authentication Secret and install with default values:**

   Create `perfsonar-mcp-auth` in the `perfsonar` namespace through your secret
   manager, with the key `PERFSONAR_MCP_AUTH_TOKEN`. For example, create it from
   a private file containing only the generated token, without a trailing newline:

```bash
kubectl create secret generic perfsonar-mcp-auth --namespace perfsonar \
  --from-file=PERFSONAR_MCP_AUTH_TOKEN=/path/to/private-token-file

helm install perfsonar-mcp ./helm/perfsonar-mcp \
  --namespace perfsonar \
  --set config.perfsonarHost=perfsonar.example.com
```

3. **Install with custom values:**

Create `values-production.yaml`:
```yaml
replicaCount: 3

config:
  perfsonarHost: "perfsonar.example.com"
  lookupServiceUrl: "https://lookup.perfsonar.net/lookup"

resources:
  limits:
    cpu: 1000m
    memory: 1Gi
  requests:
    cpu: 200m
    memory: 256Mi

autoscaling:
  enabled: true
  minReplicas: 2
  maxReplicas: 10
  targetCPUUtilizationPercentage: 80

nodeSelector:
  workload: monitoring

tolerations:
  - key: "monitoring"
    operator: "Equal"
    value: "true"
    effect: "NoSchedule"
```

Install:
```bash
helm install perfsonar-mcp ./helm/perfsonar-mcp \
  --namespace perfsonar \
  -f values-production.yaml
```

4. **Verify deployment:**
```bash
kubectl get pods -n perfsonar
kubectl logs -n perfsonar deployment/perfsonar-mcp
```

5. **Upgrade:**
```bash
helm upgrade perfsonar-mcp ./helm/perfsonar-mcp \
  --namespace perfsonar \
  -f values-production.yaml
```

6. **Uninstall:**
```bash
helm uninstall perfsonar-mcp --namespace perfsonar
```

#### Accessing the Service

The chart deploys Streamable HTTP on a ClusterIP service. Keep the backend
private, and send the bearer header when connecting:

1. **Port-forward for testing:**
```bash
kubectl port-forward -n perfsonar svc/perfsonar-mcp 8000:8000
```

   Connect your client to `http://127.0.0.1:8000/mcp`.

2. **Expose remotely if needed:** Configure a TLS ingress or reverse proxy
   separately and make sure it forwards the `Authorization` header.

### Reverse Proxy (nginx)

For web deployment with SSL/TLS, use nginx as a reverse proxy:

```nginx
# /etc/nginx/sites-available/perfsonar-mcp
server {
    listen 443 ssl http2;
    server_name perfsonar-mcp.example.com;

    ssl_certificate /etc/ssl/certs/perfsonar-mcp.crt;
    ssl_certificate_key /etc/ssl/private/perfsonar-mcp.key;

    # Security headers
    add_header X-Content-Type-Options nosniff;
    add_header X-Frame-Options DENY;
    add_header X-XSS-Protection "1; mode=block";

    # Streamable HTTP and legacy SSE, including the SSE message endpoint
    location ~ ^/(mcp|sse|messages)(/|$) {
        proxy_pass http://127.0.0.1:8000;
        proxy_http_version 1.1;
        proxy_set_header Authorization $http_authorization;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
        
        # SSE-specific settings
        proxy_buffering off;
        proxy_cache off;
        proxy_read_timeout 86400s;
    }

    # Optional: Health check endpoint
    location /health {
        proxy_pass http://127.0.0.1:8000;
        proxy_set_header Host $host;
    }
}

# Redirect HTTP to HTTPS
server {
    listen 80;
    server_name perfsonar-mcp.example.com;
    return 301 https://$server_name$request_uri;
}
```

Enable the site:
```bash
sudo ln -s /etc/nginx/sites-available/perfsonar-mcp /etc/nginx/sites-enabled/
sudo nginx -t
sudo systemctl reload nginx
```

### DevContainer (VS Code)

1. **Install prerequisites:**
   - Docker Desktop
   - VS Code with Remote-Containers extension

2. **Open in container:**
   - Open project in VS Code
   - Click "Reopen in Container" when prompted
   - All dependencies auto-installed

3. **Start development:**
```bash
python -m perfsonar_mcp
```

## Running without authentication

By default the HTTP and SSE transports require a bearer token, and the server
does not start without one. To turn authentication off, set
`PERFSONAR_MCP_AUTH_MODE=none` and leave `PERFSONAR_MCP_AUTH_TOKEN` unset. With
Helm, set `auth.mode=none`; the chart then leaves the token Secret out.

The server refuses to start if the mode is anything other than `bearer` or
`none`, or if the mode is `none` and a token is also set, so a missing Secret or
a mistyped value cannot turn authentication off by accident.

Without authentication, anyone who can reach the server can use every tool. That
includes scheduling latency, RTT and throughput tests on the `PSCHEDULER_URL`
host and every host in `PSCHEDULER_ALLOWED_HOSTS`. Before choosing this mode,
consider:

- **Whether it widens access.** perfSONAR hosts usually accept pScheduler
  requests without authentication, so this mode often grants nothing a caller
  could not do directly. It does grant more if the server can reach hosts or an
  archive that its callers cannot, or if those hosts give the server's address
  more generous pScheduler limits than they give everyone else.
- **Attribution.** The pScheduler hosts see the server's address, not the
  caller's. Their limits and logs can no longer tell one caller from another,
  and blocking an abusive caller there blocks the server for everyone.
- **Load.** Throughput tests need a host to themselves. A caller who schedules
  many of them can keep that host's regular tests from running.

If something in front of the server authenticates callers, such as a reverse
proxy or a private network, `none` leaves access control to it.

## Environment Variables

### Required
- `PERFSONAR_HOST` - Your perfSONAR host (e.g., perfsonar.example.com)
- `PERFSONAR_MCP_AUTH_TOKEN` - Required for HTTP and SSE unless
  `PERFSONAR_MCP_AUTH_MODE=none`. Generate a
  high-entropy token with `openssl rand -hex 32`. Restart the server after
  changing it, and update clients to use the new token.

### Optional
- `PERFSONAR_MCP_AUTH_MODE` - Authentication for HTTP and SSE: `bearer` (default)
  or `none`. See [Running without authentication](#running-without-authentication).
- `LOOKUP_SERVICE_URL` - Lookup service endpoint (default: https://lookup.perfsonar.net/lookup)
- `PSCHEDULER_URL` - pScheduler endpoint (default: https://{PERFSONAR_HOST}/pscheduler)
- `PSCHEDULER_ALLOWED_HOSTS` - Comma-separated hostnames of other pScheduler hosts that tasks may be scheduled on and read from (default: none). Entries are bare hostnames: no scheme, port, or path. Set `config.pschedulerAllowedHosts` when deploying with Helm.
- `PERFSONAR_CA_BUNDLE` - Path to a PEM CA bundle used instead of the default trust store for all three HTTP clients. The file must be accessible to the process; mount it into containers if necessary.
- `PERFSONAR_TLS_VERIFY` - Certificate and hostname verification for all three clients (default: `true`). Accepted values are `true`/`false`, `1`/`0`, `yes`/`no`, and `on`/`off`, case-insensitive. Invalid values cause an error. Setting it to `false` ignores `PERFSONAR_CA_BUNDLE` and exposes HTTPS traffic to interception; use only when necessary.

When `PERFSONAR_CA_BUNDLE` is not set, HTTPX also supports `SSL_CERT_FILE` and `SSL_CERT_DIR`
for configuring its default trust store.

Scheduling and status/result retrieval are restricted to allowed pScheduler hosts:
the `PSCHEDULER_URL` host plus the hosts in `PSCHEDULER_ALLOWED_HOSTS`. pScheduler
runs a task on the scheduler it was submitted to, so list every host that will be
used as a test source. Retrieval URLs must be `https://<allowed host>/pscheduler/...`
or use the `PSCHEDULER_URL` origin and base path, or be paths relative to it.

## Configuration Examples

### Claude Desktop

**macOS:** `~/Library/Application Support/Claude/claude_desktop_config.json`  
**Windows:** `%APPDATA%\Claude\claude_desktop_config.json`

```json
{
  "mcpServers": {
    "perfsonar": {
      "command": "python",
      "args": ["-m", "perfsonar_mcp"],
      "env": {
        "PERFSONAR_HOST": "perfsonar.example.com"
      }
    }
  }
}
```

### Docker Compose

```yaml
version: '3.8'

services:
  perfsonar-mcp:
    image: perfsonar-mcp:latest
    container_name: perfsonar-mcp
    environment:
      - PERFSONAR_HOST=perfsonar.example.com
      - PERFSONAR_MCP_AUTH_TOKEN=${PERFSONAR_MCP_AUTH_TOKEN:?Set PERFSONAR_MCP_AUTH_TOKEN}
      - LOOKUP_SERVICE_URL=https://lookup.perfsonar.net/lookup
    restart: unless-stopped
    ports:
      - "127.0.0.1:8000:8000"
    stdin_open: true
    tty: true
```

### Kubernetes ConfigMap

```yaml
apiVersion: v1
kind: ConfigMap
metadata:
  name: perfsonar-mcp-config
data:
  perfsonarHost: "perfsonar.example.com"
  lookupServiceUrl: "https://lookup.perfsonar.net/lookup"
  pschedulerUrl: "https://perfsonar.example.com/pscheduler"
```

## Troubleshooting

### Python

**Import errors:**
```bash
pip install -e .
# or
PYTHONPATH=/path/to/src:$PYTHONPATH python -m perfsonar_mcp
```

**Connection errors:**
```bash
# Check perfSONAR host is accessible
curl http://perfsonar.example.com/esmond/perfsonar/archive/

# Check environment variable
echo $PERFSONAR_HOST
```

### Docker

**Build errors:**
```bash
# Clean build
docker build --no-cache -t perfsonar-mcp:latest .
```

**Container not starting:**
```bash
docker logs perfsonar-mcp
```

### Kubernetes

**Pods not starting:**
```bash
kubectl describe pod -n perfsonar <pod-name>
kubectl logs -n perfsonar <pod-name>
```

**ConfigMap issues:**
```bash
kubectl get configmap -n perfsonar perfsonar-mcp-config -o yaml
```

**Resource limits:**
```bash
# Check node resources
kubectl top nodes
kubectl top pods -n perfsonar
```

## Monitoring

### Health Checks

Currently uses stdio transport, so health checks are based on process state.

### Logs

**Docker:**
```bash
docker-compose logs -f perfsonar-mcp
```

**Kubernetes:**
```bash
kubectl logs -f -n perfsonar deployment/perfsonar-mcp
kubectl logs -n perfsonar -l app.kubernetes.io/name=perfsonar-mcp --tail=100
```

### Metrics

Future enhancement: Add Prometheus metrics for:
- Request counts
- Response times
- Error rates
- Active connections

## Security

### Best Practices

1. **Network Security:**
   - Use TLS for all perfSONAR connections
   - Restrict network access with firewall rules
   - Use private networks in Kubernetes

2. **Secrets Management:**
   - Store credentials in Kubernetes Secrets
   - Use external secret managers (Vault, AWS Secrets Manager)
   - Rotate credentials regularly

3. **Container Security:**
   - Run as non-root user (UID 1000)
   - Use read-only root filesystem
   - Scan images for vulnerabilities

4. **RBAC:**
```yaml
apiVersion: rbac.authorization.k8s.io/v1
kind: Role
metadata:
  name: perfsonar-mcp-role
  namespace: perfsonar
rules:
  - apiGroups: [""]
    resources: ["configmaps"]
    verbs: ["get", "list"]
```

## Backup and Recovery

### Configuration Backup

```bash
# Helm values
helm get values perfsonar-mcp -n perfsonar > backup-values.yaml

# Kubernetes manifests
kubectl get all -n perfsonar -o yaml > backup-manifests.yaml
```

### Restore

```bash
helm install perfsonar-mcp ./helm/perfsonar-mcp \
  -n perfsonar \
  -f backup-values.yaml
```

## Performance Tuning

### Resource Allocation

Adjust based on workload:

```yaml
resources:
  limits:
    cpu: 2000m      # For high request volume
    memory: 2Gi
  requests:
    cpu: 500m
    memory: 512Mi
```

### Autoscaling

```yaml
autoscaling:
  enabled: true
  minReplicas: 3
  maxReplicas: 20
  targetCPUUtilizationPercentage: 70
  targetMemoryUtilizationPercentage: 80
```

### Connection Pooling

HTTP client uses connection pooling by default. Tune in code if needed.

## Upgrading

### Docker

```bash
# Build new version
docker build -t perfsonar-mcp:1.1.0 .

# Update compose
# Edit docker-compose.yml to use new tag

# Pull and restart
docker-compose pull
docker-compose up -d
```

### Kubernetes

```bash
# Update chart version
helm upgrade perfsonar-mcp ./helm/perfsonar-mcp \
  --namespace perfsonar \
  -f values-production.yaml

# Rollback if needed
helm rollback perfsonar-mcp -n perfsonar
```

## Support

- GitHub Issues: https://github.com/ajragusa/perfsonar-mcp/issues
- perfSONAR Docs: https://docs.perfsonar.net/
- MCP Protocol: https://modelcontextprotocol.io/
