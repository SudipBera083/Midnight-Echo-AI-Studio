import React, { useEffect, useState } from 'react';
import { Bot } from 'lucide-react';
import { studioApi } from '../api/client';
import type { AgentExecution, AgentInfo } from '../types/studio';

export const AgentMonitorPage: React.FC = () => {
  const [agents, setAgents] = useState<AgentInfo[]>([]);
  const [executions, setExecutions] = useState<AgentExecution[]>([]);
  const [error, setError] = useState('');

  useEffect(() => {
    Promise.all([studioApi.getAgents(), studioApi.getExecutions()])
      .then(([ag, ex]) => {
        setAgents(ag.agents);
        setExecutions(ex);
      })
      .catch((err) => setError(err instanceof Error ? err.message : 'Failed to load agents'));
  }, []);

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-2xl font-bold text-white">Agent Monitor</h1>
        <p className="text-sm text-slate-400">
          All 13 autonomous agents registered in the Midnight Echo AI Studio architecture
        </p>
      </div>

      {error && (
        <div className="rounded-lg bg-rose-950/50 border border-rose-700/60 px-4 py-3 text-sm text-rose-200">
          {error}
        </div>
      )}

      <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4">
        {agents.map((agent) => (
          <div
            key={agent.name}
            className="rounded-xl bg-[#131726] border border-slate-800 p-4 space-y-2"
          >
            <div className="flex items-center justify-between">
              <div className="flex items-center gap-2">
                <Bot className="h-4 w-4 text-purple-400" />
                <h3 className="text-sm font-semibold text-white">{agent.name}</h3>
              </div>
              <span className="rounded-full bg-blue-500/15 border border-blue-500/30 px-2 py-0.5 text-[10px] font-medium text-blue-300">
                Phase {agent.target_phase}
              </span>
            </div>
            <p className="text-xs text-slate-400">{agent.description}</p>
            <div className="pt-1 flex items-center justify-between text-[11px] text-slate-500">
              <span>Stage: {agent.stage}</span>
              <span>Provider: {agent.provider}</span>
            </div>
          </div>
        ))}
      </div>

      <section className="space-y-3">
        <h2 className="text-lg font-semibold text-white">Execution History</h2>
        <div className="rounded-xl bg-[#131726] border border-slate-800 overflow-x-auto">
          <table className="w-full text-left text-xs">
            <thead className="bg-slate-900/70 text-slate-400">
              <tr>
                <th className="px-4 py-3">Agent</th>
                <th className="px-4 py-3">Stage</th>
                <th className="px-4 py-3">Status</th>
                <th className="px-4 py-3">Error</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-800">
              {executions.length > 0 ? (
                executions.map((ex) => (
                  <tr key={ex.id} className="text-slate-300">
                    <td className="px-4 py-2.5 font-medium">{ex.agent_name}</td>
                    <td className="px-4 py-2.5">{ex.stage}</td>
                    <td className="px-4 py-2.5">{ex.status}</td>
                    <td className="px-4 py-2.5 text-rose-300">{ex.error_message || '—'}</td>
                  </tr>
                ))
              ) : (
                <tr>
                  <td colSpan={4} className="px-4 py-6 text-center text-slate-500">
                    No executions recorded yet.
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      </section>
    </div>
  );
};
