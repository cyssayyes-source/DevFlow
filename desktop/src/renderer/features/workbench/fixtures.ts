import configSource from '../../components/splash/config.ts?raw';
import animationSource from '../../components/splash/animation.ts?raw';
import componentSource from '../../components/splash/DevFlowSplash.tsx?raw';
import { DEFAULT_SETTINGS } from './settingsDefaults';
import type { FileArtifact, WorkbenchData } from './types';

export const FILE_ARTIFACTS: FileArtifact[] = [
  { id: 'splash-config', path: 'desktop/src/renderer/components/splash/config.ts', language: 'typescript', content: configSource },
  { id: 'splash-animation', path: 'desktop/src/renderer/components/splash/animation.ts', language: 'typescript', content: animationSource },
  { id: 'splash-component', path: 'desktop/src/renderer/components/splash/DevFlowSplash.tsx', language: 'typescript', content: componentSource },
];

export const initialData: WorkbenchData = {
  version: 1,
  workspaces: [{ id: 'devflow', name: 'DevFlow', path: 'D:/Desktop/python_learn/DevFlow' }],
  activeConversationId: 'splash-performance',
  settings: structuredClone(DEFAULT_SETTINGS),
  conversations: [
    {
      id: 'splash-performance',
      workspaceId: 'devflow',
      title: '优化启动动画的绘制性能',
      updatedAt: Date.parse('2026-12-05T10:50:00+08:00'),
      archived: false,
      draft: '',
      messages: [
        { id: 'performance-request', role: 'user', content: '优化启动动画的绘制性能，同时保持字符清晰、运动连续和高分屏显示效果。' },
        {
          id: 'performance-result',
          role: 'assistant',
          content: '运动中的代码字符已改为复用按 DPR 生成的有限字形图集，减少每帧对不同小数字号和旋转角度的重复文字栅格化。网格内固定字号的正向字符仍直接绘制，保留定格时的清晰度。\n\n场景重建和组件卸载时会释放旧图集与像素缓冲；采样用的全屏蒙版在取得网格后立即释放。窗口尺寸、字体和 DPR 变化时会重新建立场景。\n\n每帧继续完全清空画布，四阶段循环和连续代码流保持原有行为。下面可以查看相关源文件与当前动画预览。',
          activity: ['检查字符绘制与场景生命周期', '接入按 DPR 生成的字形图集', '释放旧场景和采样缓冲'],
          fileIds: ['splash-animation', 'splash-component', 'splash-config'],
          preview: true,
        },
      ],
    },
    {
      id: 'splash-design',
      workspaceId: 'devflow',
      title: '设计 DevFlow 代码启动界面',
      updatedAt: Date.parse('2026-12-05T09:00:00+08:00'),
      archived: false,
      draft: '',
      messages: [
        { id: 'design-request', role: 'user', content: '使用浅灰背景，让连续代码流逐字汇聚成 DevFlow。七个字母分别使用 C、C++、Java、Go、Python、TypeScript 和 Rust 的真实代码。' },
        {
          id: 'design-result',
          role: 'assistant',
          content: '启动界面使用浅灰背景与深色语法高亮。12 条多角度轨道中的字符沿连续路径进入字形网格，D、e、v、F、l、o、w 分别对应七种语言，并保持各自代码的字符顺序。\n\n动画按流动、汇聚、定格和散开四个阶段循环，一轮 7.3 秒。终端标记由中央的方形排列移动到文字左侧，定格时在右侧显示光标；散开后代码从屏幕边缘重新进入轨道。\n\n组件支持高分屏、窗口缩放和系统减少动态效果设置。当前预览来自本地 React 组件，尚未连接 Agent 后端。',
          activity: ['建立七种语言的真实代码语句库', '实现连续路径与字形网格采样', '调整浅色主题、终端标记和光标布局'],
          fileIds: ['splash-config', 'splash-animation', 'splash-component'],
          preview: true,
        },
      ],
    },
  ],
};
