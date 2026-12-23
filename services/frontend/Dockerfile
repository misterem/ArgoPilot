# Stage 1: install every package and build the app.
FROM node:24-slim AS build
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY . .
# Git does not keep an empty public/, so a fresh clone has none and the COPY below would fail.
RUN mkdir -p public
ENV NEXT_TELEMETRY_DISABLED=1
# Standalone output: a small server with only the packages it uses (see next.config.ts).
RUN NEXT_OUTPUT=standalone npm run build

# Stage 2: the image that runs.
FROM node:24-slim
WORKDIR /app
ENV NODE_ENV=production NEXT_TELEMETRY_DISABLED=1 HOSTNAME=0.0.0.0 PORT=3000
COPY --from=build --chown=node:node /app/.next/standalone ./
COPY --from=build --chown=node:node /app/.next/static ./.next/static
COPY --from=build --chown=node:node /app/public ./public
USER node
EXPOSE 3000
CMD ["node", "server.js"]
