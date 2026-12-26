import Markdown from 'react-markdown'
import breaks from 'remark-breaks'
import gfm from 'remark-gfm'

export default function ReportText({ text }: { text: string }) {
  return <div className="report-excerpt">
    <Markdown skipHtml remarkPlugins={[gfm, breaks]} components={{
      a: ({ href, children }) => href && /^https?:\/\//i.test(href)
        ? <a href={href} rel="noopener noreferrer" target="_blank">{children}</a>
        : <>{children}</>,
      img: ({ alt }) => <span>{alt || '图片'}</span>,
      table: ({ children }) => <div className="report-table"><table>{children}</table></div>,
    }}>{text}</Markdown>
  </div>
}
