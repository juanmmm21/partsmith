const SECTIONS = [
  { name: 'parts', title: 'Parts', href: '#/' },
  { name: 'projects', title: 'Projects', href: '#/projects' },
] as const

export function Sections({ current }: { current: 'parts' | 'projects' }) {
  return (
    <nav className="sections mode" aria-label="Sections">
      {SECTIONS.map(({ name, title, href }) => (
        <a key={name} href={href} aria-current={name === current ? 'page' : undefined}>{title}</a>
      ))}
    </nav>
  )
}
