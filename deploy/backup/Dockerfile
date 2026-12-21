FROM postgres:16-alpine
RUN apk add --no-cache gnupg rclone tzdata && mkdir -p /backups && chown postgres:postgres /backups
COPY --chmod=755 backup.sh /usr/local/bin/backup
USER postgres
ENV HOME=/tmp GNUPGHOME=/tmp/gnupg RCLONE_LOG_LEVEL=ERROR PGOPTIONS="-c client_min_messages=warning"
VOLUME /backups
HEALTHCHECK --interval=5m --timeout=30s --start-period=30m CMD ["backup", "healthy"]
ENTRYPOINT ["backup"]
CMD ["loop"]
