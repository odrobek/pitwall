FROM node:24-slim
WORKDIR /app
COPY package.json ./
COPY frontend/server.mjs ./frontend/
COPY frontend/site ./frontend/site
RUN mkdir /data && chown node:node /data
USER node
ENV PITWALL_DATA_DIR=/data
EXPOSE 8000
VOLUME /data
HEALTHCHECK --interval=30s --timeout=5s CMD node -e "fetch('http://localhost:8000/health').then(r=>{if(!r.ok)process.exitCode=1}).catch(()=>{process.exitCode=1})"
CMD ["node", "frontend/server.mjs"]
