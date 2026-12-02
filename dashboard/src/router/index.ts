import { createRouter, createWebHistory, type RouteLocationNormalized } from 'vue-router'

declare module 'vue-router' {
  interface RouteMeta {
    /** The browser tab's title on this page; a function when it depends on the URL. */
    title?: string | ((to: RouteLocationNormalized) => string)
  }
}

// One route per dashboard screen. The pages are placeholders until the task
// named next to each route builds them.
const router = createRouter({
  history: createWebHistory(import.meta.env.BASE_URL),
  routes: [
    { path: '/', redirect: '/runs' },
    // Runs list (5.2.3)
    {
      path: '/runs',
      name: 'runs',
      component: () => import('@/views/RunsListView.vue'),
      meta: { title: 'Runs' },
    },
    // Runs of one scenario side by side, by test case and step (5.8.1): /runs/compare?runs=<id>,<id>.
    // A fixed path wins over /runs/:runId whatever the order.
    {
      path: '/runs/compare',
      name: 'run-compare',
      component: () => import('@/views/RunCompareView.vue'),
      meta: { title: 'Compare runs' },
    },
    // Run detail (5.3.4)
    {
      path: '/runs/:runId',
      name: 'run-detail',
      component: () => import('@/views/RunDetailView.vue'),
      props: true,
      meta: { title: (to) => `Run ${to.params.runId}` },
    },
    // Saved scenarios (5.5.6)
    {
      path: '/scenarios',
      name: 'scenarios',
      component: () => import('@/views/ScenariosListView.vue'),
      meta: { title: 'Scenarios' },
    },
    // Scenario builder (5.5.2). A fixed path wins over /scenarios/:scenarioId whatever the order.
    {
      path: '/scenarios/new',
      name: 'scenario-new',
      component: () => import('@/views/ScenarioFormView.vue'),
      meta: { title: 'New scenario' },
    },
    // One saved scenario (5.5.6)
    {
      path: '/scenarios/:scenarioId',
      name: 'scenario-detail',
      component: () => import('@/views/ScenarioDetailView.vue'),
      props: true,
      meta: { title: (to) => `Scenario ${to.params.scenarioId}` },
    },
    // Review and approve or reject an AI-drafted scenario (5.5.3)
    {
      path: '/scenarios/:scenarioId/review',
      name: 'scenario-review',
      component: () => import('@/views/ScenarioReviewView.vue'),
      props: true,
      meta: { title: (to) => `Review ${to.params.scenarioId}` },
    },
    // System status: every range and what needs attention (5.11.2)
    {
      path: '/system',
      name: 'system',
      component: () => import('@/views/SystemView.vue'),
      meta: { title: 'System' },
    },
    // Help: how OCMER works (5.10.1)
    { path: '/help', name: 'help', component: () => import('@/views/HelpView.vue'), meta: { title: 'Help' } },
    {
      path: '/:pathMatch(.*)*',
      name: 'not-found',
      component: () => import('@/views/NotFoundView.vue'),
      meta: { title: 'Page not found' },
    },
  ],
})

// Name the page in the browser tab, so several open runs can be told apart.
router.afterEach((to) => {
  const { title } = to.meta
  document.title = `${typeof title === 'function' ? title(to) : title} | OCMER`
})

export default router
