FROM flashcatcloud/nightingale:9.3.0
COPY n9e /usr/local/bin/sreagent-n9e
COPY etc /opt/sreagent/etc
WORKDIR /var/lib/sreagent
ENTRYPOINT ["/usr/local/bin/sreagent-n9e", "-configs", "/opt/sreagent/etc"]
