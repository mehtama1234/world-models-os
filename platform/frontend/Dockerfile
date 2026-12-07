FROM node:22-bookworm-slim@sha256:be979e5523c76fa4d5ca4ebd3099078f220aa47ec39c48ad5b5df9314debd6eb AS dependencies
WORKDIR /app
COPY platform/frontend/package.json platform/frontend/package-lock.json ./
ARG HTTP_PROXY
ARG HTTPS_PROXY
ARG NO_PROXY
RUN --mount=type=secret,id=npm_ca,target=/run/secrets/npm-ca.pem,required=false \
    if [ -s /run/secrets/npm-ca.pem ]; then npm ci --no-audit --no-fund --cafile=/run/secrets/npm-ca.pem; \
    else npm ci --no-audit --no-fund; fi

FROM node:22-bookworm-slim@sha256:be979e5523c76fa4d5ca4ebd3099078f220aa47ec39c48ad5b5df9314debd6eb AS builder
WORKDIR /app
COPY --from=dependencies /app/node_modules ./node_modules
COPY platform/frontend/ ./
ARG SOURCE_COMMIT=unknown
ARG WORLDOS_BACKEND_URL=http://api:8000
ENV NEXT_TELEMETRY_DISABLED=1
ENV WORLDOS_BACKEND_URL=${WORLDOS_BACKEND_URL}
RUN npm run build

FROM node:22-bookworm-slim@sha256:be979e5523c76fa4d5ca4ebd3099078f220aa47ec39c48ad5b5df9314debd6eb AS runner
WORKDIR /app
ENV NODE_ENV=production
ENV NEXT_TELEMETRY_DISABLED=1
ENV PORT=3000
ENV HOSTNAME=0.0.0.0
RUN groupadd --system --gid 10001 worldos && useradd --system --uid 10001 --gid worldos worldos
COPY --from=builder --chown=10001:10001 /app/.next/standalone ./
COPY --from=builder --chown=10001:10001 /app/.next/static ./.next/static
COPY --from=builder --chown=10001:10001 /app/public ./public
ARG SOURCE_COMMIT=unknown
LABEL org.opencontainers.image.revision=${SOURCE_COMMIT}
USER 10001:10001
EXPOSE 3000
CMD ["node", "server.js"]
