import { Fragment, useEffect, useRef } from "react";
import Head from "next/head";
import Link from "next/link";
import { folderUrl, gameUrl, human } from "../lib/football";
import { Icon } from "./Icons";

export function Header({ onHelp, onReload, tag }) {
  return (
    <header>
      <div className="wrap">
        <Link
          href="/"
          className="brand"
          aria-label="Touchline home"
          title="Go to the football library"
        >
          <Icon name="pitch" />
          Touchline
        </Link>
        {onHelp || tag ? (
          <span className="tag">{tag || "Player highlights"}</span>
        ) : (
          <Link className="tag" href="/">
            Football library
          </Link>
        )}
        <span className="local">
          <Icon name="lock" />
          Local only
        </span>
        {onHelp ? (
          <button id="help" onClick={onHelp}>
            How to use
          </button>
        ) : (
          onReload && (
            <button
              id="reload"
              className="icon"
              aria-label="Refresh"
              title="Refresh"
              onClick={onReload}
            >
              <Icon name="refresh" />
            </button>
          )
        )}
      </div>
    </header>
  );
}

export function EditorTitle({ recording, folder, title, children }) {
  const label = recording ? "Back to game overview" : "Back to match folder";
  return (
    <div className="highlightIntro">
      <Link
        id="backGame"
        href={recording ? gameUrl(recording) : folderUrl(folder)}
        aria-label={label}
        title={label}
      >
        <Icon name="left" />
      </Link>
      <h1 id="title">{title}</h1>
      <div id="source">{children}</div>
    </div>
  );
}

function Breadcrumbs({ path, game }) {
  const parts = path.split("/").filter(Boolean);
  if (!parts.length) return null;
  return (
    <nav id="crumbs" aria-label="Breadcrumb">
      <Link href="/">Football</Link>
      {parts.map((name, i) => (
        <Fragment key={i}>
          <Icon name="go" />
          {i === parts.length - 1 ? (
            <span>{game ? "Game" : human(name)}</span>
          ) : (
            <Link href={folderUrl(parts.slice(0, i + 1).join("/"))}>{human(name)}</Link>
          )}
        </Fragment>
      ))}
    </nav>
  );
}

export function LibraryShell({ path, title, game = false, error, children, onReload }) {
  return (
    <div className="library">
      <Head>
        <title>{title + " · Touchline"}</title>
      </Head>
      <Header onReload={onReload} />
      <main className="wrap">
        <Breadcrumbs path={path} game={game} />
        {error && (
          <div id="notice" role="alert">
            {error}
          </div>
        )}
        {children ||
          (!error && (
            <div id="loadingPage" role="status">
              {game ? "Opening recording…" : "Opening the library…"}
            </div>
          ))}
      </main>
    </div>
  );
}

export function Dialog({ onClose, locked = false, children, ...props }) {
  const ref = useRef(null);
  useEffect(() => {
    const node = ref.current;
    node.showModal();
    return () => node.close();
  }, []);
  // A click on the dimmed background lands on the dialog itself, outside its box.
  // The press must start there too, so dragging a slider or a selection out does not close it.
  const pressed = useRef(false);
  function outside(e) {
    if (e.target !== ref.current) return false;
    const box = ref.current.getBoundingClientRect();
    return e.clientX < box.left || e.clientX > box.right || e.clientY < box.top || e.clientY > box.bottom;
  }
  return (
    <dialog
      {...props}
      ref={ref}
      onPointerDown={(e) => (pressed.current = outside(e))}
      onClick={(e) => {
        if (pressed.current && outside(e) && !locked) onClose();
        pressed.current = false;
      }}
      onCancel={(e) => {
        e.preventDefault();
        if (!locked) onClose();
      }}
    >
      {children}
    </dialog>
  );
}

export function Photo({ src, alt = "", ...props }) {
  return (
    <img
      key={src}
      src={src}
      alt={alt}
      onError={(e) => (e.currentTarget.hidden = true)}
      {...props}
    />
  );
}
