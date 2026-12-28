import type { ReactNode } from 'react'
import { Outlet } from 'react-router-dom'
import { PageHeader, SectionTabs } from '../components/ui'
import { distributionTabs } from '../lib/distributionRoutes'

export function DistributionCenterPage() {
  return (
    <div>
      <PageHeader title="分发管理" />
      <Outlet />
    </div>
  )
}

export function DistributionToolbar({ actions }: { actions?: ReactNode }) {
  return (
    <div className="mb-3 flex flex-wrap items-center gap-2.5">
      <SectionTabs label="分发类型" tabs={distributionTabs} />
      {actions && <div className="ml-auto flex flex-wrap items-center justify-end gap-2">{actions}</div>}
    </div>
  )
}
