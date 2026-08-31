"use client";

import { useState } from "react";
import axios from "axios";

const API = "http://127.0.0.1:8000";

interface AuthProps {
  onAuthSuccess: (token: string, email: string) => void;
}

export default function AuthScreen({ onAuthSuccess }: AuthProps) {
  const [isSignUp, setIsSignUp] = useState(false);
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [confirmPassword, setConfirmPassword] = useState("");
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

    setLoading(true);
    try {
      const endpoint = isSignUp ? "/auth/signup" : "/auth/signin";
      const response = await axios.post(`${API}${endpoint}`, {
        email,
        password,
      });

      if (response.data.token) {
        onAuthSuccess(response.data.token, response.data.email);
      } else {
        setError("Authentication failed. Please try again.");
      }
    } catch (err: any) {
      setError(
        err.response?.data?.detail || "Connection error. Please verify the server is running."
      );
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="min-h-screen w-full flex items-center justify-center bg-[#faf9f5] relative overflow-hidden font-sans">
      {/* Dynamic Background Gradients */}
      <div className="absolute top-[-20%] left-[-10%] w-[50vw] h-[50vw] rounded-full bg-gradient-to-tr from-[#cc785c]/10 to-transparent blur-[120px] pointer-events-none" />
      <div className="absolute bottom-[-20%] right-[-10%] w-[50vw] h-[50vw] rounded-full bg-gradient-to-bl from-[#c25c4a]/10 to-transparent blur-[120px] pointer-events-none" />

      {/* Auth Card Container */}
      <div className="w-full max-w-[420px] px-6 relative z-10">
        <div className="bg-white border border-[#e8e4d9] rounded-[28px] p-8 shadow-[0_12px_40px_rgba(38,36,32,0.06)] backdrop-blur-md">
          {/* Logo & Header */}
          <div className="text-center mb-8">
            <div className="w-12 h-12 rounded-2xl bg-[#cc785c] flex items-center justify-center shadow-[0_8px_20px_rgba(204,120,92,0.3)] mx-auto mb-4">
              <span className="text-lg font-bold text-white tracking-wider">A</span>
            </div>
            <h1 className="text-2xl font-bold text-[#262420] tracking-tight">
              {isSignUp ? "Create an account" : "Welcome back"}
            </h1>
            <p className="text-[13px] text-[#a8a294] mt-1.5 font-medium">
              {isSignUp ? "Start managing your intelligent PDFs" : "Sign in to access your sessions"}
            </p>
          </div>

          {/* Form */}
          <form onSubmit={handleSubmit} className="space-y-4">
            {error && (
              <div className="p-3.5 rounded-xl bg-[#fdf2f2] border border-[#fbd5d5] text-[12.5px] text-[#de3b3b] font-medium leading-relaxed animate-[shake_0.5s_ease-in-out]">
                {error}
              </div>
            )}

            <div>
              <label className="block text-[11px] font-bold text-[#8a8579] tracking-wider uppercase mb-1.5">
                Email Address
              </label>
              <input
                type="email"
                placeholder="you@example.com"
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                className="w-full h-11 px-4 rounded-xl border border-[#e8e4d9] bg-[#faf9f5] text-[13.5px] text-[#3d3929] placeholder-[#c4c0b5] outline-none focus:border-[#cc785c] focus:ring-1 focus:ring-[#cc785c] transition-all duration-200"
              />
            </div>

            <div>
              <label className="block text-[11px] font-bold text-[#8a8579] tracking-wider uppercase mb-1.5">
                Password
              </label>
              <input
                type="password"
                placeholder="••••••••"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                className="w-full h-11 px-4 rounded-xl border border-[#e8e4d9] bg-[#faf9f5] text-[13.5px] text-[#3d3929] placeholder-[#c4c0b5] outline-none focus:border-[#cc785c] focus:ring-1 focus:ring-[#cc785c] transition-all duration-200"
              />
            </div>

            {isSignUp && (
              <div className="animate-[slideDown_0.2s_ease-out]">
                <label className="block text-[11px] font-bold text-[#8a8579] tracking-wider uppercase mb-1.5">
                  Confirm Password
                </label>
                <input
                  type="password"
                  placeholder="••••••••"
                  value={confirmPassword}
                  onChange={(e) => setConfirmPassword(e.target.value)}
                  className="w-full h-11 px-4 rounded-xl border border-[#e8e4d9] bg-[#faf9f5] text-[13.5px] text-[#3d3929] placeholder-[#c4c0b5] outline-none focus:border-[#cc785c] focus:ring-1 focus:ring-[#cc785c] transition-all duration-200"
                />
              </div>
            )}

            <button
              type="submit"
              disabled={loading}
              className="w-full h-11 mt-2 bg-[#cc785c] hover:bg-[#b35f3f] disabled:bg-[#e8e4d9] text-white font-semibold text-[13.5px] rounded-xl shadow-[0_4px_12px_rgba(204,120,92,0.15)] hover:shadow-[0_6px_20px_rgba(204,120,92,0.25)] hover:translate-y-[-1px] active:translate-y-[0px] transition-all duration-200 flex items-center justify-center gap-2 cursor-pointer"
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

          {/* Toggle Switch */}
          <div className="text-center mt-6 pt-5 border-t border-[#f0eee5]">
            <p className="text-[13px] text-[#8a8579]">
              {isSignUp ? "Already have an account?" : "Don't have an account yet?"}{" "}
              <button
                type="button"
                onClick={() => {
                  setIsSignUp(!isSignUp);
                  setError(null);
                  setPassword("");
                  setConfirmPassword("");
                }}
                className="font-semibold text-[#cc785c] hover:text-[#b35f3f] cursor-pointer"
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
