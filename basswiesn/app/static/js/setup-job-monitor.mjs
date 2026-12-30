// A new server-side phase must not silently unlock a second setup operation.
export function activeJob(job) {
  return job?.status === "pending" || job?.status === "running";
}

export function knownJob(job) {
  return typeof job?.job_id === "string" && job.job_id.trim().length > 0
    && (activeJob(job) || [
      "completed", "partial_failure", "failed", "cancelled",
      "rolled_back", "rollback_failed", "rollback_limited", "rollback_not_required",
    ].includes(job.status));
}

// Job updates are read-only. Only a response for the still-current receipt
// may replace it. A dropped response cannot turn a start into a safe retry.
export function matchesJob(job, reply, matchesPlan) {
  const expected = job?.selected_device_ids;
  const ids = reply?.selected_device_ids;
  return Boolean(job?.job_id && reply?.job_id === job.job_id
    && Array.isArray(expected) && expected.length > 0
    && expected.every(id => typeof id === "string" && id.trim())
    && new Set(expected).size === expected.length
    && Array.isArray(ids) && ids.length === expected.length && expected.every(id => ids.includes(id))
    && (!job.plan?.options || matchesPlan?.(job.plan, reply)));
}

export function createSetupMonitor({clock, current, read, matchesPlan, accept, unconfirmed}) {
  let timer = null;

  function stop() {
    if (timer !== null) clock.clearInterval(timer);
    timer = null;
  }

  function watch(jobId) {
    stop();
    if (!jobId) return;
    let pending = false;
    const owner = clock.setInterval(async () => {
      if (pending || timer !== owner) return;
      const previous = current();
      if (previous?.job_id !== jobId) return stop();
      pending = true;
      try {
        const reply = await read(jobId);
        if (timer !== owner || current() !== previous) return;
        if (!knownJob(reply) || !matchesJob(previous, reply, matchesPlan)) {
          throw new Error("SETUP_JOB_MISMATCH");
        }
        if (!activeJob(reply)) stop();
        accept(reply);
      } catch (error) {
        if (timer !== owner || current() !== previous) return;
        stop();
        unconfirmed(error);
      } finally {
        pending = false;
      }
    }, 1200);
    timer = owner;
  }

  return {watch, stop};
}
