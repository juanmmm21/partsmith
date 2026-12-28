import type { ReactNode } from 'react'

function Icon({ children }: { children: ReactNode }) {
  return (
    <svg
      viewBox="0 0 20 20"
      width="20"
      height="20"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.75"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      {children}
    </svg>
  )
}

export const ArrowUp = () => <Icon><path d="M10 16V4.500M5 9l5-5 5 5" /></Icon>
export const Stop = () => <Icon><rect x="6" y="6" width="8" height="8" rx="1.5" fill="currentColor" /></Icon>
export const Check = () => <Icon><path d="m4.5 10.5 3.5 3.5 7.5-8" /></Icon>
export const Close = () => <Icon><path d="m5.5 5.5 9 9m0-9-9 9" /></Icon>
export const Alert = () => <Icon><path d="M10 4v7.500M10 15.700v.1" /></Icon>
export const Plus = () => <Icon><path d="M10 4.500v11M4.5 10h11" /></Icon>
export const Download = () => <Icon><path d="M10 3.500v9M6 9l4 4 4-4M4 16.500h12" /></Icon>
export const Trash = () => (
  <Icon><path d="M4 5.500h12M8 5.500v-2h4v2M5.5 5.500l.7 11h7.600l.7-11M8.5 8.500v5M11.5 8.500v5" /></Icon>
)
export const Spark = () => (
  <Icon><path d="M10 3v3.500M10 13.500V17M3 10h3.500M13.5 10H17M5.3 5.300l2 2M12.7 12.700l2 2M14.7 5.300l-2 2M7.3 12.700l-2 2" /></Icon>
)
export const Frame = () => (
  <Icon><path d="M3.5 7V4.500a1 1 0 0 1 1-1H7M13 3.500h2.500a1 1 0 0 1 1 1V7M16.5 13v2.500a1 1 0 0 1-1 1H13M7 16.500H4.500a1 1 0 0 1-1-1V13" /></Icon>
)
