# Development image (`pnpm dev`): never a deployment's. A Node LTS, pinned by
# digest, and the pnpm version package.json names (installed with npm: Node 25
# and later ship without Corepack).
FROM node:26.15.1-alpine@sha256:5f34ae846dc28d3666d2929d94301a3cf79ca946c36f467525ee869dfb171e33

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
