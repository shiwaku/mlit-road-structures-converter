import { active, all, fmt, gradeOrder, grades, kindOrder, kinds, type Filters } from './data.ts'
import { icon } from './icons.ts'
import type { Summary } from './spatial.ts'
import { click, el, element, text } from './ui.ts'

export class Selector {
  readonly values = { ...all }
  private last?: Summary
  private boxes: [keyof Filters, number, HTMLInputElement][] = []

  constructor(private onChange: () => void) {
    for (const i of gradeOrder) {
      const grade = grades[i]
      const tag = `<span class="key" style="--grade:${grade.color}"><i></i>${grade.mark}</span>`
      this.row('grades', i, tag, grade.label)
    }
    for (const i of kindOrder) {
      const [kind, label] = kinds[i]
      this.row('kinds', i, icon(kind), label)
    }
    for (const node of document.querySelectorAll<HTMLButtonElement>('[data-group]')) {
      const group = node.dataset.group as keyof Filters
      node.onclick = () => {
        this.values[group] = this.values[group] === all[group] ? 0 : all[group]
        this.sync()
      }
    }
    click('reset', () => this.reset())
    click('clear-empty', () => this.reset())
  }
  private row(group: keyof Filters, i: number, mark: string, label: string) {
    const line = document.createElement('label')
    line.className = 'filter-row'
    line.innerHTML = `<input type="checkbox" checked aria-label="${label}">
      ${mark}<span class="field-name">${label}</span>
      <span id="${group}-${i}" class="field-count">—</span>
      <span class="tick">${icon('check', 14)}</span>`
    const input = line.querySelector('input')!
    this.boxes.push([group, i, input])
    input.onchange = () => {
      this.values[group] ^= 1 << i
      this.sync()
    }
    el(group).append(line)
  }
  reset() {
    Object.assign(this.values, all)
    this.sync()
  }
  get filtered() {
    return this.values.grades !== all.grades || this.values.kinds !== all.kinds
  }
  private sync() {
    for (const [group, index, input] of this.boxes) input.checked = active(this.values[group], index)
    for (const action of document.querySelectorAll<HTMLButtonElement>('[data-group]')) {
      const key = action.dataset.group as keyof Filters
      action.textContent = this.values[key] === all[key] ? 'すべて解除' : 'すべて選択'
    }
    el('app').classList.toggle('filtered', this.filtered)
    this.onChange()
  }
  clearCounts() {
    this.last = undefined
    text('number', '—')
    text('mobile-number', '—')
    text('baseline', '')
    el('empty').hidden = true
    for (const [section, i] of this.boxes) text(section + '-' + i, '—')
    el('strip').replaceChildren()
    el('mobile-strip').replaceChildren()
  }
  update(summary: Summary) {
    const same =
      this.last?.count === summary.count &&
      this.last.total === summary.total &&
      this.last.grades.every((n, i) => n === summary.grades[i]) &&
      this.last.kinds.every((n, i) => n === summary.kinds[i])
    this.last = summary
    text('number', fmt(summary.count))
    text('mobile-number', fmt(summary.count))
    text('mobile-caption', this.filtered ? '絞り込み結果' : '表示範囲の施設')
    text('baseline', this.filtered ? ' / ' + fmt(summary.total) + ' 件' : '')
    el('empty').hidden = !this.filtered || !summary.total || summary.count > 0
    if (!same) {
      for (const [section, i] of this.boxes) text(section + '-' + i, fmt(summary[section][i]))
    }
    const stripes = gradeOrder.flatMap((i) => {
      const count = summary.grades[i]
      if (!count || !active(this.values.grades, i)) return []
      const stripe = element('span', '')
      stripe.style.backgroundColor = grades[i].color
      stripe.style.flexGrow = String(count)
      return [stripe]
    })
    el('strip').replaceChildren(...stripes)
    el('mobile-strip').replaceChildren(...stripes.map((x) => x.cloneNode(true)))
  }
}
