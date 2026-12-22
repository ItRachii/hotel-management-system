import '@testing-library/jest-dom/vitest'
import { installFakes } from './test-utils'

beforeEach(() => {
  installFakes()
})

afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
})
