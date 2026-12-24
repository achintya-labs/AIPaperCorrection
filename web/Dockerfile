# Node 26 (the current LTS). Astro 7 needs Node >= 22.23.4; CI tests the same major (node-version in .github/workflows/ci.yml).
FROM docker.io/library/node:26-slim AS build
WORKDIR /app
COPY package*.json ./
RUN --mount=type=cache,target=/root/.npm npm ci
COPY . .
ENV ASTRO_TELEMETRY_DISABLED=1
RUN npm run build

FROM docker.io/library/node:26-slim
WORKDIR /app
ENV HOST=0.0.0.0 PORT=4321 NODE_ENV=production
COPY package*.json ./
COPY --from=build /app/node_modules ./node_modules
COPY --from=build /app/dist ./dist
# The release this image belongs to, shown in the footer: the release workflow passes the tag, ./run.sh up passes `git describe` in a checkout.
# Declared last so a new version rebuilds only this layer.
ARG APP_VERSION=dev
ENV APP_VERSION=$APP_VERSION
USER node
EXPOSE 4321
CMD ["node", "./dist/server/entry.mjs"]
