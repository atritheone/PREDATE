import { useRef, type KeyboardEvent, type ReactNode } from 'react'
import { huntMapName, type Operation } from '../../shared/types'

const huntLabel = (hunt: Operation): string => `${hunt.name} - ${huntMapName(hunt.map)}`

export function HuntPicker({
  hunts,
  selected,
  disabled,
  editDisabled,
  deleteDisabled,
  select,
  showScores,
  requestEdit,
  requestDelete,
}: {
  hunts: Operation[]
  selected?: Operation
  disabled: boolean
  editDisabled: boolean
  deleteDisabled: boolean
  select: (id: string) => void
  showScores: (id: string) => void
  requestEdit: (hunt: Operation) => void
  requestDelete: (hunt: Operation) => void
}): ReactNode {
  const trigger = useRef<HTMLButtonElement>(null)
  const options = useRef<HTMLUListElement>(null)

  const close = (): void => {
    if (!options.current?.matches(':popover-open')) return
    options.current.hidePopover()
    trigger.current?.focus()
  }

  const scoresButton = (hunt: Operation): ReactNode => (
    <button
      type="button"
      className="hunt-scores"
      aria-label={`Scores for ${huntLabel(hunt)}`}
      title="Scores"
      onClick={() => {
        close()
        showScores(hunt.id)
      }}
    >
      <span className="hunt-scores-glyph" aria-hidden="true" />
    </button>
  )

  const deleteButton = (hunt: Operation): ReactNode =>
    hunt.id !== 'main' && (
      <button
        type="button"
        className="hunt-delete"
        aria-label={`Delete save: ${huntLabel(hunt)}`}
        title="Delete Save"
        disabled={deleteDisabled}
        onClick={() => {
          close()
          requestDelete(hunt)
        }}
      >
        ×
      </button>
    )

  const editButton = (hunt: Operation): ReactNode => (
    <button
      type="button"
      className="hunt-edit"
      aria-label={`Edit save: ${huntLabel(hunt)}`}
      title="Edit"
      disabled={editDisabled}
      onClick={() => {
        close()
        requestEdit(hunt)
      }}
    >
      <span className="hunt-edit-glyph" aria-hidden="true" />
    </button>
  )

  const moveFocus = (event: KeyboardEvent<HTMLUListElement>): void => {
    if (event.key !== 'ArrowDown' && event.key !== 'ArrowUp') return
    event.preventDefault()
    const rows = [...event.currentTarget.querySelectorAll<HTMLButtonElement>('.hunt-option')]
    const current = rows.findIndex((row) => row.parentElement?.contains(event.target as Node))
    const direction = event.key === 'ArrowDown' ? 1 : -1
    rows[current + direction]?.focus()
  }

  return (
    <div className="field hunt-picker">
      <span id="hunt-label">Hunt</span>
      <div className="hunt-field">
        <button
          type="button"
          className="hunt-trigger"
          id="operation"
          aria-labelledby="hunt-label hunt-value"
          popoverTarget="hunt-options"
          ref={trigger}
          disabled={disabled || !selected}
          onClick={(event) => {
            event.preventDefault()
            if (options.current?.matches(':popover-open')) {
              close()
            } else {
              options.current?.showPopover({ source: event.currentTarget })
              options.current?.querySelector<HTMLButtonElement>('[aria-current="true"]')?.focus()
            }
          }}
          onKeyDown={(event) => {
            if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
              event.preventDefault()
              event.currentTarget.click()
            }
          }}
        >
          <span id="hunt-value">{selected ? huntLabel(selected) : 'No Saved Hunts'}</span>
        </button>
        {selected && scoresButton(selected)}
        {selected && editButton(selected)}
        {selected && deleteButton(selected)}
      </div>
      <ul
        className="hunt-options"
        id="hunt-options"
        aria-labelledby="hunt-label"
        popover="auto"
        ref={options}
        onKeyDown={moveFocus}
      >
        {hunts.map((hunt) => (
          <li key={hunt.id}>
            <button
              type="button"
              className="hunt-option"
              aria-current={hunt.id === selected?.id ? 'true' : undefined}
              title={huntLabel(hunt)}
              disabled={disabled}
              onClick={() => {
                close()
                select(hunt.id)
              }}
            >
              {huntLabel(hunt)}
            </button>
            {scoresButton(hunt)}
            {editButton(hunt)}
            {deleteButton(hunt)}
          </li>
        ))}
      </ul>
    </div>
  )
}
