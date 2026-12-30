# Isolated test data layer. Never use as a deployment image.
ARG TIMED_TEST_IMAGE
FROM ${TIMED_TEST_IMAGE}
USER 0:0
COPY --chown=10001:10001 fixture-config/ /run/basswiesn-ap2-config/
RUN chmod 0600 /run/basswiesn-ap2-config/activation.json && \
    chmod 0644 /run/basswiesn-ap2-config/*.conf /run/basswiesn-ap2-config/network-lease.json && \
    chown 10001:10001 /run/basswiesn-ap2-config && \
    chmod 0700 /run/basswiesn-ap2-config
USER 10001:10001
