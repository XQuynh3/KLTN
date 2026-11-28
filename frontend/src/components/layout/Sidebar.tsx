import {
  Layers3,
  Database,
  ChartNoAxesColumnIncreasing,
  Sparkles,
  ClipboardCheck,
  type LucideIcon,
} from 'lucide-react'

import './Sidebar.css'

export type SidebarItem =
  | 'data'
  | 'analytics'
  | 'ai-summary'
  | 'evaluation'

type SidebarProps = {
  activeItem?: SidebarItem
  onNavigate?: (item: SidebarItem) => void
}

type NavigationItem = {
  id: SidebarItem
  label: string
  description: string
  icon: LucideIcon
}

const navigationItems: NavigationItem[] = [
  {
    id: 'data',
    label: 'Dataset',
    description: 'Upload, validate & preprocess',
    icon: Database,
  },
  {
    id: 'analytics',
    label: 'Experiment Setup',
    description: 'Configure question & scope',
    icon: ChartNoAxesColumnIncreasing,
  },
  {
    id: 'ai-summary',
    label: 'Baseline Results',
    description: 'Generate and compare summaries',
    icon: Sparkles,
  },
  {
    id: 'evaluation',
    label: 'Evaluation Workspace',
    description: 'Independent human review & Auto comparison',
    icon: ClipboardCheck,
  },
]

function Sidebar({
  activeItem = 'data',
  onNavigate,
}: SidebarProps) {
  return (
    <aside className="sidebar">
      <div className="sidebar__brand">
        <div className="sidebar__logo">
          <Layers3 size={26} strokeWidth={2.2} />
        </div>

        <div className="sidebar__brand-text">
          <h1>Data Analytics</h1>
          <p>AI-Powered Data Summaries</p>
        </div>
      </div>

      <nav
        className="sidebar__nav"
        aria-label="Main navigation"
      >
        {navigationItems.map((item) => {
          const Icon = item.icon
          const isActive = activeItem === item.id

          return (
            <button
              key={item.id}
              type="button"
              className={`sidebar__item ${
                isActive ? 'sidebar__item--active' : ''
              }`}
              onClick={() => onNavigate?.(item.id)}
            >
              <span className="sidebar__active-line" />

              <span className="sidebar__item-icon">
                <Icon size={22} strokeWidth={1.8} />
              </span>

              <span className="sidebar__item-content">
                <span className="sidebar__item-label">
                  {item.label}
                </span>

                <span className="sidebar__item-description">
                  {item.description}
                </span>
              </span>
            </button>
          )
        })}
      </nav>
    </aside>
  )
}

export default Sidebar
