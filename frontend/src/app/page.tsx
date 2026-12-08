"use client";

import React, { useEffect, useState } from "react";
import { apiFetch, getAuthToken, setAuthToken } from "@/lib/api";
import { HealthResponse, LoginResponse, User } from "@/lib/types";
import { useTheme } from "@/components/ThemeProvider";
import { ExecutiveDashboard } from "@/components/ExecutiveDashboard";
import { Moon, Sun, ShieldCheck, Lock } from "lucide-react";

export default function HomePage() {
  const { theme, toggleTheme } = useTheme();
  const [user, setUser] = useState<User | null>(null);
  const [health, setHealth] = useState<HealthResponse | null>(null);
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [fullName, setFullName] = useState("System Administrator");
  const [setupRequired, setSetupRequired] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    const boot = async () => {
      try {
        const h = await apiFetch<HealthResponse>("/api/v1/health");
        setHealth(h);
        const st = await apiFetch<{ setup_required: boolean }>("/api/v1/auth/setup-status");
        setSetupRequired(st.setup_required);
      } catch {
        // backend may not be running
      }

      const token = getAuthToken();
      if (token) {
        try {
          const me = await apiFetch<User>("/api/v1/auth/me");
          setUser(me);
        } catch {
          setAuthToken(null);
        }
      }
      setLoading(false);
    };
    boot();
  }, []);

  const handleLogin = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    try {
      if (setupRequired) {
        await apiFetch("/api/v1/auth/setup", {
          method: "POST",
          body: JSON.stringify({ email, full_name: fullName, password }),
        });
        setSetupRequired(false);
      }
      const res = await apiFetch<LoginResponse>("/api/v1/auth/login", {
        method: "POST",
        body: JSON.stringify({ email, password }),
      });
      setAuthToken(res.access_token);
      setUser(res.user);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Authentication failed");
    }
  };

  const handleLogout = () => {
    setAuthToken(null);
    setUser(null);
  };

  if (loading) {
    return (
      <div className="min-h-screen flex items-center justify-center text-sm text-slate-400">
        Initializing AIC RAISE Executive Intelligence...
      </div>
    );
  }

  if (!user) {
    return (
      <div className="min-h-screen flex items-center justify-center px-4 bg-slate-50 dark:bg-slate-950">
        <div className="w-full max-w-md rounded-2xl border border-slate-200 dark:border-slate-800 bg-white dark:bg-slate-900 p-8 shadow-xl">
          <div className="flex items-center justify-between mb-6">
            <div className="flex items-center gap-2.5">
              <div className="h-9 w-9 rounded-lg bg-indigo-600 flex items-center justify-center text-white">
                <ShieldCheck className="h-5 w-5" />
              </div>
              <div>
                <h1 className="text-base font-semibold tracking-tight">AIC RAISE</h1>
                <p className="text-xs text-slate-500 dark:text-slate-400">
                  Executive Email Intelligence
                </p>
              </div>
            </div>
            <button
              onClick={toggleTheme}
              className="p-2 rounded-lg border border-slate-200 dark:border-slate-800 hover:bg-slate-100 dark:hover:bg-slate-800"
              aria-label="Toggle theme"
            >
              {theme === "dark" ? <Sun className="h-4 w-4" /> : <Moon className="h-4 w-4" />}
            </button>
          </div>

          <form onSubmit={handleLogin} className="space-y-4">
            {setupRequired && (
              <div>
                <label className="block text-xs font-medium mb-1.5 text-slate-600 dark:text-slate-300">
                  Administrator Full Name
                </label>
                <input
                  type="text"
                  value={fullName}
                  onChange={(e) => setFullName(e.target.value)}
                  required
                  className="w-full rounded-lg border border-slate-300 dark:border-slate-700 bg-transparent px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-indigo-500"
                />
              </div>
            )}
            <div>
              <label className="block text-xs font-medium mb-1.5 text-slate-600 dark:text-slate-300">
                {setupRequired ? "Initial Administrator Email" : "Email Address"}
              </label>
              <input
                type="email"
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                required
                placeholder="admin@example.org"
                className="w-full rounded-lg border border-slate-300 dark:border-slate-700 bg-transparent px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-indigo-500"
              />
            </div>
            <div>
              <label className="block text-xs font-medium mb-1.5 text-slate-600 dark:text-slate-300">
                Password
              </label>
              <input
                type="password"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                required
                placeholder={setupRequired ? "Minimum 12 characters" : "Enter password"}
                className="w-full rounded-lg border border-slate-300 dark:border-slate-700 bg-transparent px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-indigo-500"
              />
            </div>
            {error && (
              <div className="rounded-lg bg-red-500/10 border border-red-500/30 px-3 py-2 text-xs text-red-500">
                {error}
              </div>
            )}
            <button
              type="submit"
              className="w-full flex items-center justify-center gap-2 rounded-lg bg-indigo-600 hover:bg-indigo-500 text-white py-2.5 text-sm font-medium transition"
            >
              <Lock className="h-4 w-4" />
              {setupRequired ? "Create Initial Administrator" : "Sign In to Executive Console"}
            </button>
          </form>

          {health && (
            <div className="mt-6 pt-4 border-t border-slate-200 dark:border-slate-800 text-xs text-slate-500 dark:text-slate-400 flex items-center justify-between">
              <span>API: {health.status}</span>
              <span>
                Gmail: {health.integrations.gmail.mode} · AI:{" "}
                {health.integrations.ai_provider.provider}
              </span>
            </div>
          )}
        </div>
      </div>
    );
  }

  return <ExecutiveDashboard user={user} onLogout={handleLogout} />;
}
