import { useId, useRef, useState } from 'react'
import { Search, X } from 'lucide-react'
import { versionLabel, type Version } from './StrategyVersions'

type Props = {
  label: string; options: Version[]; selected: string[]; limit?: number; onChange: (ids: string[]) => void
}

export function VersionPicker({ label, options, selected, limit, onChange }: Props) {
  const listId = useId()
  const [open, show] = useState(false)
  const [query, search] = useState('')
  const [active, highlight] = useState(0)
  const list = useRef<HTMLDivElement>(null)
  const full = !!limit && selected.length >= limit
  const name = (row: Version) => versionLabel(row) + (row.interval ? ' · ' + row.interval + ' 分钟' : '')
  const terms = query.trim().toLowerCase().split(/\s+/)
  const matches = open ? options.filter(row => !selected.includes(row.id)
    && terms.every(term => name(row).toLowerCase().includes(term))) : []

  function close() {
    show(false)
    search('')
    highlight(0)
  }
  function add(id: string) {
    if (!full && !selected.includes(id)) onChange([...selected, id])
    close()
  }
  return <div className="version-picker" role="group" aria-label={label}>
    <label htmlFor={listId + '-search'}>{label}
      <span aria-live="polite">已选 {selected.length}{limit && ' / ' + limit}</span>
    </label>
    <div className="picker-input">
      <Search />
      <input id={listId + '-search'} aria-label={'搜索' + label} autoComplete="off"
        role="combobox" aria-autocomplete="list" aria-expanded={open} aria-controls={open ? listId : undefined}
        aria-activedescendant={matches[active] && listId + '-' + active} disabled={full}
        placeholder={full ? '已选满版本，移除后可继续选择' : '输入名称或版本号，选择策略'}
        value={query} onFocus={() => show(true)} onClick={() => show(true)} onBlur={close}
        onChange={event => {
          // A search term alone leaves the current comparison valid.
          event.stopPropagation()
          search(event.target.value)
          show(true)
          highlight(0)
        }}
        onKeyDown={event => {
          if (event.nativeEvent.isComposing) return
          if (event.key === 'Enter') {
            event.preventDefault()
            if (matches[active]) add(matches[active].id)
            else show(true)
          } else if (event.key === 'Escape') {
            event.stopPropagation()
            close()
          } else if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
            event.preventDefault()
            show(true)
            if (!matches.length) return
            const next = (active + (event.key === 'ArrowDown' ? 1 : -1) + matches.length) % matches.length
            highlight(next)
            list.current?.children[next].scrollIntoView({block: 'nearest'})
          }
        }} />
      {open && <div ref={list} className="picker-options" role="listbox" aria-label={label} id={listId}
        onMouseDown={event => event.preventDefault()}>
        {matches.map((row, i) => <button type="button" key={row.id} id={listId + '-' + i} role="option"
          tabIndex={-1} aria-selected={active === i} onClick={() => add(row.id)}>
          {name(row)}
        </button>)}
        {!matches.length && <p>{options.length === selected.length ? '已选择全部版本' : '没有匹配的版本'}</p>}
      </div>}
    </div>
    <div className="picker-selected">
      {selected.map(id => {
        const row = options.find(s => s.id === id)!
        return <button type="button" key={id} aria-label={'移除 ' + versionLabel(row)}
          onClick={() => onChange(selected.filter(key => key !== id))}>{name(row)}<X /></button>
      })}
      {!selected.length && <p>请至少选择一个策略版本。</p>}
    </div>
  </div>
}
