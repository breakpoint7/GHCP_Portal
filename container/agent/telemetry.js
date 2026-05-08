/**
 * Telemetry – structured logging and event emitter for the session agent.
 */

import { EventEmitter } from "events";

class Telemetry extends EventEmitter {
  /**
   * @param {string} sessionId
   */
  constructor(sessionId) {
    super();
    this.sessionId = sessionId;
    /** @type {Array<{timestamp: string, event: string, session_id: string, data: any}>} */
    this.entries = [];
  }

  /**
   * Record a structured log entry and emit it.
   * @param {string} event
   * @param {Record<string, any>} data
   */
  log(event, data = {}) {
    const entry = {
      timestamp: new Date().toISOString(),
      event,
      session_id: this.sessionId,
      data,
    };
    this.entries.push(entry);
    this.emit("entry", entry);

    // Also log to stdout for docker logs / debugging
    console.log(JSON.stringify(entry));
  }

  /** Return all collected entries. */
  getEntries() {
    return { session_id: this.sessionId, entries: this.entries };
  }
}

export { Telemetry };
