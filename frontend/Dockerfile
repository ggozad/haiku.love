FROM node:26-slim
RUN npm install -g pnpm@12.21.0
WORKDIR /app/frontend
COPY frontend/package.json frontend/pnpm-lock.yaml ./
RUN pnpm install --frozen-lockfile
# /preview lists the apps from the repo when it is built.
COPY evals/cases.yaml /app/evals/cases.yaml
COPY evals/reference /app/evals/reference
COPY tests/apps /app/tests/apps
COPY frontend ./
RUN pnpm run build
EXPOSE 3000
CMD ["pnpm", "start"]
