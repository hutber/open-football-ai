import { useState } from "react";
import { api, gameApi } from "../lib/football";
import { Dialog } from "./Shell";
import { Icon } from "./Icons";

function label(player) {
  const { number, position } = player.profile || player;
  return [player.name, number && "#" + number, position].filter(Boolean).join(" · ");
}

async function changeRoster(key, id, remove) {
  const base = gameApi(key);
  // The editor can stay open while another tab updates the game or Python restarts.
  const game = await api(base + "/overview");
  if (!Array.isArray(game.removed_players)) {
    throw Error("The local service hasn't loaded player removal yet. Try again after it restarts.");
  }
  const destination = remove ? game.removed_players : game.players;
  if (destination.some((p) => p.id === id)) return game;
  return api(base + (remove ? "/remove-player" : "/restore-player"), { id });
}

export function RemovePlayer({ gameKey, player, disabled, onRemoved }) {
  const [open, setOpen] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  function close() {
    setOpen(false);
    setError("");
  }
  async function remove() {
    setSaving(true);
    try {
      const updated = await changeRoster(gameKey, player.id, true);
      close();
      onRemoved(updated);
    } catch (e) {
      setError(e.message);
    } finally {
      setSaving(false);
    }
  }
  const action = "Remove " + label(player) + " from this game";
  return (
    <>
      <button
        type="button"
        className="icon removePlayer"
        aria-label={action}
        title={action}
        disabled={disabled}
        onClick={() => setOpen(true)}
      >
        <Icon name="trash" />
      </button>
      {open && (
        <Dialog className="rosterDialog" aria-labelledby="removalTitle" onClose={close} locked={saving}>
          <h2 id="removalTitle">Remove player from this game?</h2>
          <p>
            <strong>{label(player)}</strong>
          </p>
          <p>
            You can restore this player and their reviews from <b>Removed players</b> on the game page.
            Saved views and exported videos stay on disk.
          </p>
          {error && <p role="alert">{error}</p>}
          <div className="actions">
            <button type="button" disabled={saving} onClick={close}>
              Cancel
            </button>
            <button
              type="button"
              className="confirmRemoval"
              disabled={saving || disabled}
              onClick={remove}
            >
              <Icon name="trash" /> {saving ? "Removing…" : "Remove player"}
            </button>
          </div>
        </Dialog>
      )}
    </>
  );
}

export function RemovedPlayers({ game, onRestored }) {
  const [open, setOpen] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  if (!game.removed_players?.length) return null;
  async function restore(id) {
    setSaving(true);
    try {
      const updated = await changeRoster(game.key, id, false);
      setOpen(false);
      onRestored(updated);
    } catch (e) {
      setError(e.message);
    } finally {
      setSaving(false);
    }
  }
  return (
    <>
      <button
        className="removedPlayers"
        onClick={() => {
          setError("");
          setOpen(true);
        }}
      >
        <Icon name="restore" /> Removed players ({game.removed_players.length})
      </button>
      {open && (
        <Dialog
          className="rosterDialog"
          aria-labelledby="removedTitle"
          onClose={() => setOpen(false)}
          locked={saving}
        >
          <div className="titleLine">
            <h2 id="removedTitle">Removed players</h2>
            <button className="icon" aria-label="Close" disabled={saving} onClick={() => setOpen(false)}>
              <Icon name="x" />
            </button>
          </div>
          {game.removed_players.map((p) => (
            <div className="restoreRow" key={p.id}>
              <div>
                <strong>{label(p)}</strong>
                <p>
                  {p.touches} {p.touches === 1 ? "touch" : "touches"}
                </p>
              </div>
              <button disabled={saving || game.busy} onClick={() => restore(p.id)}>
                <Icon name="restore" /> Restore
              </button>
            </div>
          ))}
          {error && <p role="alert">{error}</p>}
        </Dialog>
      )}
    </>
  );
}
