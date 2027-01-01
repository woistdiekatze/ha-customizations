class SpotifyAlbumsCard extends HTMLElement {
  static getStubConfig() { return {}; }

  // Card editor in the UI: leave "artist" empty to get the search box.
  static getConfigForm() {
    return {
      schema: [{ name: "artist", selector: { text: {} } }],
      computeLabel: () => "Fixed artist (empty = search box)",
    };
  }

  setConfig(config) {
    this._config = config || {};
    if (!this.shadowRoot) this._build();
    this._applyArtist();
  }

  _applyArtist() {
    const artist = String(this._config.artist || "").trim();
    this.shadowRoot.querySelector("form").style.display = artist ? "none" : "";
    if (artist === this._fixed) return;
    const first = this._fixed === undefined;
    this._fixed = artist;
    clearTimeout(this._timer);
    this._request = (this._request || 0) + 1; // drop results still on the way
    this._status("");
    this.shadowRoot.querySelector(".grid").replaceChildren();
    // wait while the name is being typed in the card editor
    if (artist) this._timer = setTimeout(() => this._load(), first ? 0 : 800);
  }

  _load() {
    // without hass yet, "set hass" calls this again
    if (this._hass && this._fixed) this._search(this._fixed);
    else this._waiting = Boolean(this._fixed);
  }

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
        button.append { background: var(--secondary-background-color);
          color: var(--primary-text-color); }
        .status { margin: 8px 0; color: var(--secondary-text-color); }
        .grid { display: grid; gap: 12px;
          grid-template-columns: repeat(auto-fill, minmax(140px, 1fr)); }
        .album { display: flex; flex-direction: column; gap: 6px; }
        img, .nocover { width: 100%; aspect-ratio: 1; border-radius: 8px; cursor: pointer;
          background: var(--divider-color); }
        .name { flex: 1; }
        .row { display: flex; gap: 6px; }
        .row button { flex: 1; display: flex; align-items: center; justify-content: center;
          gap: 4px; }
      </style>
      <ha-card>
        <form><input placeholder="Artist" aria-label="Artist"><button>Search</button></form>
        <div class="status" role="status"></div>
        <div class="grid"></div>
      </ha-card>`;
    this.shadowRoot.querySelector("form").addEventListener("submit", (ev) => {
      ev.preventDefault();
      this._search(this.shadowRoot.querySelector("input").value.trim());
    });
  }

  set hass(hass) {
    this._hass = hass;
    if (this._waiting) {
      this._waiting = false;
      this._load();
    }
  }

  getCardSize() { return 8; }

  getGridOptions() { return { columns: "full" }; }

  _status(text) { this.shadowRoot.querySelector(".status").textContent = text; }

  async _search(artist) {
    if (!artist) return;
    const request = (this._request = (this._request || 0) + 1);
    this._status("Searching…");
    this.shadowRoot.querySelector(".grid").replaceChildren();
    try {
      const result = await this._hass.callWS({ type: "spotify_albums/search", artist });
      if (request !== this._request) return; // a newer search is running
      this._status(result.artist ? `${result.artist}: ${result.albums.length} albums` +
          (result.partial ? " (via search, may be incomplete)" : "") : "No artist found");
      this.shadowRoot.querySelector(".grid")
        .replaceChildren(...result.albums.map((a) => this._album(a)));
    } catch (err) {
      if (request === this._request) this._status(err.message);
    }
  }

  async _send(action, album) {
    this._status("…");
    try {
      await this._hass.callWS({ type: `spotify_albums/${action}`, uri: album.uri });
      this._status(`${action === "play" ? "Playing" : "Added to end of playlist"}: ${album.name}`);
    } catch (err) {
      this._status(err.message);
    }
  }

  _album(album) {
    const el = (tag, cls, text) => {
      const node = document.createElement(tag);
      if (cls) node.className = cls;
      if (text) node.textContent = text;
      return node;
    };
    const root = el("div", "album");
    const cover = album.image ? el("img") : el("div", "nocover");
    if (album.image) { cover.src = album.image; cover.alt = album.name; }
    cover.addEventListener("click", () => this._send("play", album));
    const row = el("div", "row");
    for (const [label, action, icon] of [["Play", "play", "mdi:play"], ["Add", "append", "mdi:playlist-plus"]]) {
      const button = el("button", action);
      const symbol = el("ha-icon");
      symbol.setAttribute("icon", icon);
      button.append(symbol, el("span", "", label));
      button.addEventListener("click", () => this._send(action, album));
      row.append(button);
    }
    root.append(cover, el("div", "name", album.name), row);
    return root;
  }
}

if (!customElements.get("spotify-albums-card")) {
  customElements.define("spotify-albums-card", SpotifyAlbumsCard);
  window.customCards = window.customCards || [];
  window.customCards.push({
    type: "spotify-albums-card",
    name: "Spotify Albums",
    description: "An artist's albums with Play and Add to playlist",
  });
}
