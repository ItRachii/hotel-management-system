import { useEffect, useState } from 'react'
import { clearSession, loadSession, onSessionExpired, saveSession, type Session } from './api'
import { Dashboard } from './Dashboard'
import { Login } from './Login'

export default function App({ initialSession }: { initialSession?: Session }) {
  const [session, setSession] = useState<Session | null>(() => {
    // Stored at once: the dashboard's first requests read the token from storage.
    if (initialSession) saveSession(initialSession)
    return initialSession ?? loadSession()
  })

  useEffect(() => onSessionExpired(() => setSession(null)), [])

  function signIn(next: Session) {
    saveSession(next)
    setSession(next)
  }

  function signOut() {
    clearSession()
    setSession(null)
  }

  if (!session) return <Login onSignedIn={signIn} />
  return <Dashboard key={session.token} role={session.role} onSignOut={signOut} />
}
