import { useEffect, useRef, useState } from 'react';
import { RefreshCw } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { canRetryRunObservation, type RunObservationBridge, type RunStoreState } from '../../../shared/runObservation';

export function RunObservationNotice({ state, available, bridge }: {
  state: RunStoreState | null; available: boolean; bridge: Pick<RunObservationBridge, 'retryRunObservation'>;
}) {
  const { t } = useTranslation();
  const [pending, setPending] = useState(false);
  const [failed, setFailed] = useState(false);
  const inFlight = useRef(false);
  const current = useRef(state);
  current.current = state;
  const mounted = useRef(true);
  useEffect(() => { mounted.current = true; return () => { mounted.current = false; }; }, []);
  useEffect(() => { setFailed(false); }, [state]);
  if (!canRetryRunObservation(state)) return null;
  const retry = async () => {
    if (!available || inFlight.current || !canRetryRunObservation(current.current)) return;
    const original = current.current!;
    inFlight.current = true; setPending(true); setFailed(false);
    try {
      const result = await bridge.retryRunObservation(original.selection);
      if (mounted.current && current.current === original) setFailed(!result.ok);
    } catch { if (mounted.current && current.current === original) setFailed(true); }
    finally { inFlight.current = false; if (mounted.current) setPending(false); }
  };
  return <div className="wb-catalog-alert" role="status"><span>{t(failed ? '任务记录重连失败，请重试。' : '任务记录连接已中断')}</span>
    <button className="wb-icon small" type="button" disabled={!available || pending}
      aria-label={t('重新连接任务记录')} title={t('重新连接任务记录')} onClick={() => void retry()}><RefreshCw size={15} /></button>
  </div>;
}
