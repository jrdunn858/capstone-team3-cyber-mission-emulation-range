import { createRouter, createWebHistory } from 'vue-router'

// One route per dashboard screen. The pages are placeholders until the task
// named next to each route builds them.
const router = createRouter({
  history: createWebHistory(import.meta.env.BASE_URL),
  routes: [
    { path: '/', redirect: '/runs' },
    // Runs list (5.2.3)
    { path: '/runs', name: 'runs', component: () => import('@/views/RunsListView.vue') },
    // Run detail (5.3.4)
    {
      path: '/runs/:runId',
      name: 'run-detail',
      component: () => import('@/views/RunDetailView.vue'),
      props: true,
    },
    // Scenario builder (5.5.2)
    {
      path: '/scenarios/new',
      name: 'scenario-new',
      component: () => import('@/views/ScenarioFormView.vue'),
    },
    // Review and approve or reject an AI-drafted scenario (5.5.3)
    {
      path: '/scenarios/:scenarioId/review',
      name: 'scenario-review',
      component: () => import('@/views/ScenarioReviewView.vue'),
      props: true,
    },
    // System status: every range and what needs attention (5.11.2)
    { path: '/system', name: 'system', component: () => import('@/views/SystemView.vue') },
    // Help: how OCMER works (5.10.1)
    { path: '/help', name: 'help', component: () => import('@/views/HelpView.vue') },
    {
      path: '/:pathMatch(.*)*',
      name: 'not-found',
      component: () => import('@/views/NotFoundView.vue'),
    },
  ],
})

export default router
