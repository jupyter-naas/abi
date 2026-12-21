# Development image (`pnpm dev`): never a deployment's. A Node LTS, pinned by
# digest, and the pnpm version package.json names (installed with npm: Node 25
# and later ship without Corepack).
FROM node:26.14.0-alpine@sha256:454d0b047f8c94058fee4e5c4c05c6ff84eb61989321c334cbb6f343f295a9eb

WORKDIR /app

RUN npm install -g pnpm@8.15.0
RUN apk add --no-cache inotify-tools

COPY pnpm-lock.yaml pnpm-workspace.yaml package.json turbo.json ./
COPY apps/web ./apps/web
COPY languages.json ./languages.json

WORKDIR /app/apps/web

RUN pnpm install --frozen-lockfile

ENV NODE_ENV=development
ENV PORT=3000
ENV NEXT_TELEMETRY_DISABLED=1

EXPOSE 3000

CMD ["sh", "-ec", "pnpm dev"]

#CMD ["sh", "-ec", "if [ ! -f node_modules/.modules.yaml ]; then pnpm install --frozen-lockfile; fi; pnpm build; pnpm start --hostname 0.0.0.0 --port ${PORT:-3000} & SERVER_PID=$!; trap 'kill $SERVER_PID 2>/dev/null || true' INT TERM EXIT; while inotifywait -r -e modify,create,delete,move --exclude '(^|/)(node_modules|\\.next|\\.git)(/|$)' .; do if pnpm build; then kill $SERVER_PID 2>/dev/null || true; wait $SERVER_PID 2>/dev/null || true; pnpm start --hostname 0.0.0.0 --port ${PORT:-3000} & SERVER_PID=$!; fi; done"]
