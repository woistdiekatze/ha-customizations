class SpotifyPodcastCard extends HTMLElement {
  static getStubConfig() { return {}; }

  // Card editor in the UI: leave "podcast" empty to get the search box.
  static getConfigForm() {
    const labels = {
      podcast: "Fixed podcast (empty = search box)",
      skip: "Skip titles containing (comma separated)",
      skip_finished: "Skip already finished episodes",
    };
    return {
      schema: [
        { name: "podcast", selector: { text: {} } },
        { name: "skip", selector: { text: {} } },
        { name: "skip_finished", selector: { boolean: {} } },
      ],
      computeLabel: (field) => labels[field.name],
    };
  }

  setConfig(config) {
    this._config = config || {};
    if (!this.shadowRoot) this._build();
    const fixed = String(this._config.podcast || "").trim();
    const key = JSON.stringify([fixed, this._config.skip || "", Boolean(this._config.skip_finished)]);
    this.shadowRoot.querySelector("form").style.display = fixed ? "none" : "";
    if (key === this._key) return;
    const first = this._key === undefined;
    this._key = key;
    clearTimeout(this._timer);
    this._clear();
    this._name = "";
    this._waiting = false;
    // wait while the name is being typed in the card editor
    if (fixed) this._timer = setTimeout(() => this._load(fixed), first ? 0 : 800);
  }

  set hass(hass) {
    this._hass = hass;
    if (this._waiting) {
      this._waiting = false;
      this._load(this._name);
    }
  }

  getCardSize() { return 6; }

  _build() {
    this.attachShadow({ mode: "open" });
    this.shadowRoot.innerHTML = `
      <style>
        ha-card { display: block; padding: 16px; }
        form { display: flex; gap: 8px; }
        input { flex: 1; min-width: 0; font: inherit; padding: 8px; border-radius: 8px;
          border: 1px solid var(--divider-color); background: var(--card-background-color);
          color: var(--primary-text-color); }
        button { font: inherit; cursor: pointer; padding: 8px 12px; border: 0; border-radius: 8px;
          background: var(--primary-color); color: var(--text-primary-color); }
        .row { display: flex; gap: 8px; }
        .refresh { background: var(--secondary-background-color); color: var(--primary-text-color); }
        .play { flex: 1; display: flex; align-items: center; justify-content: center; gap: 4px; }
        .status { margin: 8px 0; color: var(--secondary-text-color); }
        ol { max-height: 320px; overflow: auto; padding-left: 24px; margin: 8px 0 0; }
        small { color: var(--secondary-text-color); }
      </style>
      <ha-card>
        <form><input placeholder="Podcast" aria-label="Podcast"><button>Search</button></form>
        <div class="status" role="status"></div>
        <div class="row">
          <button class="play"><ha-icon icon="mdi:play"></ha-icon><span>Play</span></button>
          <button class="refresh" aria-label="Refresh"><ha-icon icon="mdi:refresh"></ha-icon></button>
        </div>
        <ol></ol>
      </ha-card>`;
    this.shadowRoot.querySelector("form").addEventListener("submit", (ev) => {
      ev.preventDefault();
      this._load(this.shadowRoot.querySelector("input").value.trim());
    });
    this.shadowRoot.querySelector(".play").addEventListener("click", () => this._play());
    this.shadowRoot.querySelector(".refresh")
      .addEventListener("click", () => this._load(this._name, true));
  }

  _status(text) { this.shadowRoot.querySelector(".status").textContent = text; }

  _clear() {
    this._request = (this._request || 0) + 1; // drop results still on the way
    this._status("");
    this.shadowRoot.querySelector(".row").style.display = "none";
    this.shadowRoot.querySelector("ol").replaceChildren();
  }

  _message(type) {
    return { type: `spotify_albums/${type}`, podcast: this._name, skip: this._config.skip || "",
      skip_finished: Boolean(this._config.skip_finished) };
  }

  async _load(name, fresh = false) {
    if (!name) return;
    this._clear();
    this._name = name;
    if (!this._hass) {
      this._waiting = true; // "set hass" calls this again
      return;
    }
    const request = this._request;
    this._status("Searching…");
    try {
      const result = await this._hass.callWS({ ...this._message("podcast"), fresh });
      if (request !== this._request) return;
      if (!result.show) return this._status("No podcast found");
      this.shadowRoot.querySelector(".row").style.display = "";
      this.shadowRoot.querySelector(".play").style.display = result.episodes.length ? "" : "none";
      if (!result.episodes.length) return this._status(`${result.show}: nothing new`);
      const minute = Math.floor(result.position_ms / 60000);
      this._status(`${result.show}: ${result.episodes.length} to play` +
        (result.position_ms ? `, resumes at minute ${minute}` : ""));
      this.shadowRoot.querySelector("ol").replaceChildren(...result.episodes.map((episode) => {
        const item = document.createElement("li");
        const date = document.createElement("small");
        date.textContent = ` ${episode.date || ""}`;
        item.append(episode.name, date);
        return item;
      }));
    } catch (err) {
      if (request === this._request) this._status(err.message);
    }
  }

  async _play() {
    this._status("…");
    try {
      const result = await this._hass.callWS(this._message("podcast_play"));
      this._status(`Playing ${result.show} (${result.count} episodes)`);
    } catch (err) {
      this._status(err.message);
    }
  }
}

if (!customElements.get("spotify-podcast-card")) {
  customElements.define("spotify-podcast-card", SpotifyPodcastCard);
  window.customCards = window.customCards || [];
  window.customCards.push({
    type: "spotify-podcast-card",
    name: "Spotify Podcast",
    description: "Play a podcast from the oldest unfinished episode",
  });
}
