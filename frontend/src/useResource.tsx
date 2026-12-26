import { useEffect, useState } from 'react'
import { api } from './api'

export function useResource<T>(path: string, token: string, revision = 0) {
  const [data, setData] = useState<T>()
  const [error, setError] = useState('')
  const [attempt, setAttempt] = useState(0)
  useEffect(() => {
    let stale = false
    setError('')
    api<T>(path, token).then(value => {
      if (!stale) setData(value)
    }).catch(problem => {
      if (!stale) setError(problem instanceof TypeError ? '连接中断，暂时无法读取。' : problem.message)
    })
    return () => { stale = true }
  }, [path, token, revision, attempt])
  const fallback = error
    ? <div className="load-feedback" role="alert">{error}<button onClick={() => setAttempt(n => n + 1)}>重试</button></div>
    : !data && <p className="load-feedback">正在读取…</p>
  return { data, fallback }
}
