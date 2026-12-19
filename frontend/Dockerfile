FROM node:24-alpine AS deps
WORKDIR /app
# From where the packages come, for places where this one is slow: NPM_REGISTRY in .env. npm swaps the registry.npmjs.org URLs in package-lock.json for this registry.
ARG NPM_REGISTRY=https://registry.npmjs.org/
COPY package.json package-lock.json ./
RUN npm ci --registry=$NPM_REGISTRY

FROM node:24-alpine AS build
WORKDIR /app
ENV NEXT_TELEMETRY_DISABLED=1
COPY --from=deps /app/node_modules ./node_modules
COPY . .
RUN npm run build

FROM node:24-alpine AS run
WORKDIR /app
ENV NODE_ENV=production \
    NEXT_TELEMETRY_DISABLED=1 \
    PORT=3000 \
    HOSTNAME=0.0.0.0
RUN addgroup -S -g 1001 nodejs && adduser -S -u 1001 -G nodejs nextjs
COPY --from=build /app/public ./public
COPY --from=build --chown=nextjs:nodejs /app/.next/standalone ./
COPY --from=build --chown=nextjs:nodejs /app/.next/static ./.next/static
# The page /privacy shows it. `docs` is the folder of that name, see docker-compose.yml.
COPY --from=docs PRIVACY.md /docs/PRIVACY.md
USER nextjs
EXPOSE 3000
CMD ["node", "server.js"]
