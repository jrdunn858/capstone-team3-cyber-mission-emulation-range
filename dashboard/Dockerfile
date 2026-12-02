# The operator dashboard, built for production and served by nginx (5.6.5).
#
# compose.app.yaml builds it from the repository root, since the type check reads the scenario
# format and the AI catalog from data/. By hand, from the repository root:
#   docker build -f dashboard/Dockerfile -t ocmer-dashboard .

# --- Build stage: install the locked dependencies, then type-check and build into dist/.
FROM node:24-alpine AS build

WORKDIR /repo/dashboard

# Dependencies first, so editing the dashboard's code doesn't reinstall them on every build.
COPY dashboard/package.json dashboard/package-lock.json ./
RUN --mount=type=cache,target=/root/.npm npm ci --no-audit --no-fund

COPY data/ /repo/data/
COPY dashboard/ ./

# The Help page links to the API docs, which nginx forwards to the backend on the same address.
ARG VITE_API_DOCS_URL=/docs
ENV VITE_API_DOCS_URL=$VITE_API_DOCS_URL
RUN npm run build

# --- Runtime stage: nginx serves dist/ and forwards the API to the backend (nginx.conf).
FROM nginx:1.29-alpine

COPY dashboard/nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=build /repo/dashboard/dist /usr/share/nginx/html
