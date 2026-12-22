import { useState } from "react";
import "./landing.css";

export function Landing() {
  const [banner, setBanner] = useState(true);
  return (
    <main className="page">
      {banner && (
        <div className="banner">
          <span>✨ New: receipt scanning</span>
          <button className="close" onClick={() => setBanner(false)}>
            <svg width="12" height="12" viewBox="0 0 12 12">
              <path d="M1 1l10 10M11 1L1 11" stroke="currentColor" />
            </svg>
          </button>
        </div>
      )}
      <h1 className="title">🚀 Tally</h1>
      <p className="lead">Shared expenses for flatmates.</p>
      <div className="cards">
        <section className="card card-a"><h2>⚡ Fast</h2><p>Add an expense in seconds.</p></section>
        <section className="card card-b"><h2>🔒 Secure</h2><p>Your data stays yours.</p></section>
        <section className="card card-c"><h2>🎯 Simple</h2><p>See who owes whom.</p></section>
      </div>
    </main>
  );
}
