"use client";

import { useState } from "react";
import { api, errorText } from "./client";

interface AuthProps {
  onAuthSuccess: (email: string) => void;
}

export default function AuthScreen({ onAuthSuccess }: AuthProps) {
  const [isSignUp, setIsSignUp] = useState(false);
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [confirmPassword, setConfirmPassword] = useState("");
  const [rememberMe, setRememberMe] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);

    if (!email || !password) {
      setError("Please fill in all fields");
      return;
    }

    if (isSignUp && password !== confirmPassword) {
      setError("Passwords do not match");
      return;
    }

    if (
      (isSignUp && password.length < 10) ||
      new TextEncoder().encode(password).length > 72
    ) {
      setError(
        "Use at least 10 characters for signup and at most 72 UTF-8 bytes.",
      );
      return;
    }
    setLoading(true);
    try {
      const endpoint = isSignUp ? "/auth/signup" : "/auth/signin";
      const response = await api.post(
        endpoint,
        { email, password, remember_me: rememberMe },
        { withCredentials: true }, // ← send/receive cookies
      );

      if (response.data.email) {
        onAuthSuccess(response.data.email);
      } else {
        setError("Authentication failed. Please try again.");
      }
    } catch (err) {
      setError(errorText(err));
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="min-h-screen w-full flex items-center justify-center bg-[#faf9f5] relative overflow-hidden font-sans">
      {/* Dynamic Background Gradients */}
      <div className="absolute top-[-20%] left-[-10%] w-[50vw] h-[50vw] rounded-full bg-gradient-to-tr from-[#9e4a31]/10 to-transparent blur-[120px] pointer-events-none" />
      <div className="absolute bottom-[-20%] right-[-10%] w-[50vw] h-[50vw] rounded-full bg-gradient-to-bl from-[#c25c4a]/10 to-transparent blur-[120px] pointer-events-none" />

      {/* Auth Card Container */}
      <div className="w-full max-w-[420px] px-6 relative z-10">
        <div className="bg-white border border-[#e8e4d9] rounded-[28px] p-8 shadow-[0_12px_40px_rgba(38,36,32,0.06)] backdrop-blur-md">
          {/* Logo & Header */}
          <div className="text-center mb-8">
            <div className="w-12 h-12 rounded-2xl bg-[#9e4a31] flex items-center justify-center shadow-[0_8px_20px_rgba(204,120,92,0.3)] mx-auto mb-4">
              <span className="text-lg font-bold text-white tracking-wider">
                A
              </span>
            </div>
            <h1 className="text-2xl font-bold text-[#262420] tracking-tight">
              {isSignUp ? "Create an account" : "Welcome back"}
            </h1>
            <p className="text-[13px] text-[#696458] mt-1.5 font-medium">
              {isSignUp
                ? "Start managing your intelligent PDFs"
                : "Sign in to access your sessions"}
            </p>
          </div>

          {/* Form */}
          <form onSubmit={handleSubmit} className="space-y-4">
            {error && (
              <div
                role="alert"
                className="p-3.5 rounded-xl bg-[#fdf2f2] border border-[#fbd5d5] text-[12.5px] text-[#de3b3b] font-medium leading-relaxed animate-[shake_0.5s_ease-in-out]"
              >
                {error}
              </div>
            )}

            <div>
              <label
                htmlFor="email"
                className="block text-[11px] font-bold text-[#676152] tracking-wider uppercase mb-1.5"
              >
                Email Address
              </label>
              <input
                id="email"
                autoComplete="email"
                type="email"
                placeholder="you@example.com"
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                className="w-full h-11 px-4 rounded-xl border border-[#e8e4d9] bg-[#faf9f5] text-[13.5px] text-[#3d3929] placeholder-[#696458] outline-none focus:border-[#9e4a31] focus:ring-1 focus:ring-[#9e4a31] transition-all duration-200"
              />
            </div>

            <div>
              <label
                htmlFor="password"
                className="block text-[11px] font-bold text-[#676152] tracking-wider uppercase mb-1.5"
              >
                Password
              </label>
              <input
                id="password"
                autoComplete={isSignUp ? "new-password" : "current-password"}
                type="password"
                placeholder={
                  isSignUp ? "At least 10 characters" : "Enter password"
                }
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                className="w-full h-11 px-4 rounded-xl border border-[#e8e4d9] bg-[#faf9f5] text-[13.5px] text-[#3d3929] placeholder-[#696458] outline-none focus:border-[#9e4a31] focus:ring-1 focus:ring-[#9e4a31] transition-all duration-200"
              />
            </div>

            {isSignUp && (
              <div className="animate-[slideDown_0.2s_ease-out]">
                <label
                  htmlFor="confirm"
                  className="block text-[11px] font-bold text-[#676152] tracking-wider uppercase mb-1.5"
                >
                  Confirm Password
                </label>
                <input
                  id="confirm"
                  autoComplete="new-password"
                  type="password"
                  placeholder={
                    isSignUp ? "At least 10 characters" : "Enter password"
                  }
                  value={confirmPassword}
                  onChange={(e) => setConfirmPassword(e.target.value)}
                  className="w-full h-11 px-4 rounded-xl border border-[#e8e4d9] bg-[#faf9f5] text-[13.5px] text-[#3d3929] placeholder-[#696458] outline-none focus:border-[#9e4a31] focus:ring-1 focus:ring-[#9e4a31] transition-all duration-200"
                />
              </div>
            )}

            {/* Remember Me */}
            <label className="flex items-center gap-2.5 cursor-pointer select-none group">
              <div className="relative">
                <input
                  type="checkbox"
                  checked={rememberMe}
                  onChange={(e) => setRememberMe(e.target.checked)}
                  className="sr-only peer"
                />
                <div className="w-[18px] h-[18px] rounded-md border-2 border-[#d5d0c4] bg-[#faf9f5] peer-checked:bg-[#9e4a31] peer-checked:border-[#9e4a31] transition-all duration-200 flex items-center justify-center">
                  <svg
                    className="w-3 h-3 text-white opacity-0 peer-checked:opacity-100 transition-opacity"
                    viewBox="0 0 12 12"
                    fill="none"
                    stroke="currentColor"
                    strokeWidth="2"
                    strokeLinecap="round"
                    strokeLinejoin="round"
                  >
                    <path d="M2.5 6L5 8.5L9.5 3.5" />
                  </svg>
                </div>
              </div>
              <span className="text-[13px] text-[#6b6558] group-hover:text-[#3d3929] transition-colors">
                Remember me on this device
              </span>
            </label>

            <button
              type="submit"
              disabled={loading}
              className="w-full h-11 mt-2 bg-[#9e4a31] hover:bg-[#92452a] disabled:bg-[#e8e4d9] text-white font-semibold text-[13.5px] rounded-xl shadow-[0_4px_12px_rgba(204,120,92,0.15)] hover:shadow-[0_6px_20px_rgba(204,120,92,0.25)] hover:translate-y-[-1px] active:translate-y-[0px] transition-all duration-200 flex items-center justify-center gap-2 cursor-pointer"
            >
              {loading ? (
                <div className="w-5 h-5 rounded-full border-2 border-white/30 border-t-white animate-spin" />
              ) : isSignUp ? (
                "Sign up"
              ) : (
                "Sign in"
              )}
            </button>
          </form>

          {/* Info text about remember me */}
          {!rememberMe && (
            <p className="text-[11px] text-[#696458] text-center mt-3 italic">
              Session expires in 1 hour without &quot;Remember me&quot;
            </p>
          )}

          {/* Toggle Switch */}
          <div className="text-center mt-6 pt-5 border-t border-[#f0eee5]">
            <p className="text-[13px] text-[#676152]">
              {isSignUp
                ? "Already have an account?"
                : "Don't have an account yet?"}{" "}
              <button
                type="button"
                onClick={() => {
                  setIsSignUp(!isSignUp);
                  setError(null);
                  setPassword("");
                  setConfirmPassword("");
                }}
                className="font-semibold text-[#9e4a31] hover:text-[#92452a] cursor-pointer"
              >
                {isSignUp ? "Sign in" : "Sign up"}
              </button>
            </p>
          </div>
        </div>
      </div>
    </div>
  );
}
