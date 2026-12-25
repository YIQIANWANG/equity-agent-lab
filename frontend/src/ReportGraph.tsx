import { useLayoutEffect, useRef } from 'react'

export type Graph = { edges: {
  from_name: string; to_name: string; relation: string; evidence: string; inferred: boolean
}[] }

// Nodes share a vertical spine. Downstream and return paths run on opposite sides.
// Reuse a lane only when the two paths do not touch, including their end points.
function layout(edges: Graph['edges']) {
  const names = [...new Set(edges.flatMap(e => [e.from_name, e.to_name]))]
  const lanes = { left: [] as number[], right: [] as number[] }
  const paths = edges.map((edge, index) => {
    const from = names.indexOf(edge.from_name), to = names.indexOf(edge.to_name)
    return { edge, index, from, to, low: Math.min(from, to), high: Math.max(from, to), lane: 0 }
  })
  for (const path of [...paths].sort((a,b) => a.low - b.low || a.high - b.high)) {
    const side = path.from > path.to ? lanes.left : lanes.right
    const available = side.findIndex(end => end < path.low)
    path.lane = available < 0 ? side.length : available
    side[path.lane] = path.high
  }
  return { names, paths, lanes }
}

function figure(doc: Document, graph: Graph) {
  const {names, paths, lanes} = layout(graph.edges)
  const frame = doc.createElement('figure')
  frame.className = 'report-graph'
  frame.style.cssText = 'margin:24px 0;min-width:0;overflow-wrap:anywhere'
  const title = doc.createElement('h3')
  title.textContent = '关系图'
  const scroll = doc.createElement('div')
  scroll.style.cssText = 'overflow-x:auto;margin:14px 0;background:#f5f9f8;border-radius:12px'
  const svg = doc.createElementNS('http://www.w3.org/2000/svg', 'svg')
  svg.setAttribute('role', 'img')
  svg.setAttribute('aria-label', '有向关系图，编号对应下方论据')
  const left = 20 + lanes.left.length * 34
  const width = left + 184 + 20 + lanes.right.length * 34
  const height = names.length * 92 + 12
  svg.setAttribute('viewBox', `0 0 ${width} ${height}`)
  svg.setAttribute('width', String(width))
  svg.setAttribute('height', String(height))
  svg.style.cssText = 'display:block;margin:auto;max-width:none;font:14px system-ui,sans-serif'
  scroll.append(svg)
  const list = doc.createElement('ol')
  list.style.cssText = 'margin:0;padding:0;list-style:none;line-height:1.65'
  frame.append(title, scroll, list)

  function draw(tag: string, attributes: Record<string,string|number>, label = '') {
    const node = doc.createElementNS(svg.namespaceURI, tag)
    for (const [key,value] of Object.entries(attributes)) node.setAttribute(key, String(value))
    if (label) node.textContent = label
    svg.append(node)
  }
  const center = (i: number) => i * 92 + 52
  for (const [i, name] of names.entries()) {
    const letters = Array.from(name)
    draw('rect', {x:left, y:center(i)-31, width:184, height:62, rx:10, fill:'#fff', stroke:'#bfd9d3'})
    const lines = letters.length > 10 ? [letters.slice(0,10), letters.slice(10)] : [letters]
    lines.forEach((line,j) => draw('text', {
      x:left+92, y:center(i)+5+(j-(lines.length-1)/2)*20, 'text-anchor':'middle', fill:'#143835',
    }, line.join('')))
  }
  for (const {edge, index, from, to, lane} of paths) {
    const direction = from > to ? -1 : 1
    const x = direction < 0 ? left : left+184
    const rail = x + direction * (32+lane*34)
    const color = edge.inferred ? '#a85c16' : '#087461'
    // Offset the endpoints of parallel edges without changing their order.
    const port = (i: number) => {
      const nearby = paths.filter(p => (p.from === i || p.to === i) && (p.from > p.to) === (direction < 0))
      return center(i) + (nearby.findIndex(p => p.index === index) - (nearby.length-1)/2) * Math.min(10, 44/nearby.length)
    }
    const y = from === to ? center(from)-20 : port(from)
    const target = from === to ? center(to)+20 : port(to)
    const mid = from === to ? center(from) : center(from)+46*direction
    draw('path', {d:`M ${x} ${y} H ${rail} V ${target} H ${x + direction*8}`, fill:'none',
      stroke:color, 'stroke-width':2, 'stroke-linejoin':'round', 'stroke-dasharray':edge.inferred ? '5 3' : 'none'})
    draw('polygon', {points:[x,target,x+direction*9,target-4,x+direction*9,target+4].join(' '),fill:color})
    draw('circle', {cx:rail, cy:mid, r:11, fill:color})
    draw('text', {x:rail, y:mid+4, fill:'#fff','font-size':12,'text-anchor':'middle'}, String(index+1))

    const row = doc.createElement('li')
    row.style.cssText = 'padding:12px 0;border-bottom:1px solid #e3ecea'
    const heading = doc.createElement('strong')
    heading.style.color = color
    heading.textContent = [index+1, edge.inferred ? '推断' : '事实', edge.from_name + ' → ' + edge.to_name].join(' · ')
    const relation = doc.createElement('div')
    relation.textContent = edge.relation
    const evidence = doc.createElement('div')
    evidence.style.color = '#516768'
    evidence.textContent = '依据　' + edge.evidence
    row.append(heading, relation, evidence)
    list.append(row)
  }
  return frame
}

export function ReportGraph({graph}: {graph?: Graph|null}) {
  const ref = useRef<HTMLDivElement>(null)
  useLayoutEffect(() => {
    if (graph?.edges.length && ref.current) ref.current.replaceChildren(figure(ref.current.ownerDocument, graph))
  }, [graph])
  return graph?.edges.length ? <div ref={ref} /> : null
}

export function appendGraph(doc: Document, graph?: Graph|null) {
  if (graph?.edges.length) doc.body.append(figure(doc, graph))
}
