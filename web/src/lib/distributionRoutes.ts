export const distributionRoutes = {
  live: '/distribution/live',
  epg: '/distribution/epg',
  logos: '/distribution/logos',
} as const

export const distributionTabs = [
  { to: distributionRoutes.live, label: '直播分发' },
  { to: distributionRoutes.epg, label: '节目单分发' },
  { to: distributionRoutes.logos, label: '台标分发' },
] as const
