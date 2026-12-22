import { useState, type FormEvent } from 'react'
import { api, ApiError, type Session } from './api'

export function Login({ onSignedIn }: { onSignedIn: (session: Session) => void }) {
  const [username, setUsername] = useState('')
  const [password, setPassword] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)

  async function submit(event: FormEvent) {
    event.preventDefault()
    setBusy(true)
    setError('')
    try {
      const { token, role } = await api.login(username, password)
      onSignedIn({ token, role })
    } catch (failure) {
      setError(failure instanceof ApiError && failure.status === 401
        ? 'Wrong username or password'
        : 'Could not sign in. Try again.')
      setPassword('')
      setBusy(false)
    }
  }

  return (
    <main className="login">
      <form className="login-form" onSubmit={submit}>
        <h1>Room board</h1>
        <label>
          Username
          <input name="username" autoComplete="username" required autoFocus
            value={username} onChange={(event) => setUsername(event.target.value)} />
        </label>
        <label>
          Password
          <input name="password" type="password" autoComplete="current-password" required
            value={password} onChange={(event) => setPassword(event.target.value)} />
        </label>
        <p className="notice" role="alert">{error}</p>
        <button type="submit" className="button button-primary" disabled={busy}>Sign in</button>
      </form>
    </main>
  )
}
