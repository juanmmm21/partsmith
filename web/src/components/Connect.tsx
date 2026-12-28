import { useEffect, useRef, useState } from 'react'
import type { Connection } from '../connection.ts'
import { isReady } from '../connection.ts'
import type { Provider } from '../types.ts'
import { Close } from './icons.tsx'

interface Props {
  open: boolean
  providers: Provider[]
  connection: Connection | null
  onSave: (connection: Connection) => void
  onClose: () => void
}

export function Connect({ open, providers, connection, onSave, onClose }: Props) {
  const dialog = useRef<HTMLDialogElement>(null)
  const [draft, setDraft] = useState<Connection>(blank(providers))
  useEffect(() => {
    if (open) {
      setDraft(connection ?? blank(providers))
      dialog.current?.showModal()
    } else dialog.current?.close()
  }, [open, connection, providers])
  const provider = providers.find((item) => item.name === draft.provider)

  return (
    <dialog
      ref={dialog}
      className="connect"
      aria-labelledby="connect-title"
      onClose={onClose}
      onClick={(event) => event.target === dialog.current && onClose()}
    >
      <form
        onSubmit={(event) => {
          event.preventDefault()
          onSave(draft)
        }}
      >
        <header>
          <h2 id="connect-title">Your AI</h2>
          <button type="button" className="icon-button" aria-label="Close" onClick={onClose}><Close /></button>
        </header>
        <p>It writes the design. partsmith builds it, measures it and sends it back until it is right.</p>
        <fieldset className="choices">
          <legend className="visually-hidden">Service</legend>
          {providers.map((item) => (
            <label key={item.name}>
              <input
                type="radio"
                name="provider"
                checked={draft.provider === item.name}
                onChange={() => setDraft({ ...draft, provider: item.name, key: '', model: item.models[0] ?? '' })}
              />
              <span>{item.title}</span>
            </label>
          ))}
        </fieldset>
        {provider?.needs_key && (
          <label className="field">
            <span>API key</span>
            <input
              type="password"
              autoComplete="off"
              spellCheck={false}
              value={draft.key}
              onChange={(event) => setDraft({ ...draft, key: event.target.value.trim() })}
            />
          </label>
        )}
        {provider && provider.models.length > 0 ? (
          <label className="field">
            <span>Model</span>
            <select value={draft.model} onChange={(event) => setDraft({ ...draft, model: event.target.value })}>
              {provider.models.map((name) => <option key={name}>{name}</option>)}
            </select>
          </label>
        ) : (
          <label className="field">
            <span>Model</span>
            <input
              type="text"
              spellCheck={false}
              autoCapitalize="off"
              value={draft.model}
              placeholder={provider?.default_model}
              onChange={(event) => setDraft({ ...draft, model: event.target.value.trim() })}
            />
          </label>
        )}
        {provider?.name === 'local' && provider.models.length === 0 && (
          <p className="hint">No local models found. Start Ollama, or any server with the same API, and reload.</p>
        )}
        {provider?.needs_key && (
          <label className="check">
            <input
              type="checkbox"
              checked={draft.remember}
              onChange={(event) => setDraft({ ...draft, remember: event.target.checked })}
            />
            <span>Remember the key in this browser</span>
          </label>
        )}
        {provider?.needs_key && (
          <p className="hint">The key passes through this workshop on its way to {provider.title}. It is never saved there.</p>
        )}
        <button type="submit" className="button primary" disabled={!isReady(draft, providers)}>Use it</button>
      </form>
    </dialog>
  )
}

function blank(providers: Provider[]): Connection {
  const first = providers.find((item) => item.models.length > 0) ?? providers[0]
  return { provider: first?.name ?? '', model: first?.models[0] ?? '', key: '', remember: false }
}
