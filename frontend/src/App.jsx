import { useCallback, useEffect, useState } from "react";
import { api } from "./api.js";

const TRIGGERS = [
  ["bid_received", "A bid is received"],
  ["rank_change", "Supplier ranking changes"],
  ["l1_change", "Lowest bidder (L1) changes"],
];

function formatDate(value) {
  return new Intl.DateTimeFormat(undefined, {
    year: "numeric",
    month: "short",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
    hourCycle: "h23",
    timeZoneName: "short",
  }).format(new Date(value));
}

function money(value, currency) {
  if (value == null) return "No bids";
  return new Intl.NumberFormat(undefined, {
    style: "currency",
    currency,
    maximumFractionDigits: 2,
  }).format(Number(value));
}

function App() {
  const [users, setUsers] = useState([]);
  const [user, setUser] = useState(null);
  const [auctions, setAuctions] = useState([]);
  const [selectedAuction, setSelectedAuction] = useState(null);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const isBuyer = user?.role === "buyer";

  const loadAuctions = useCallback(async () => {
    if (!user) return;
    try {
      const result = await api("/auctions", user.id);
      setAuctions(result);
      if (selectedAuction) {
        const detail = await api(`/auctions/${selectedAuction.id}`, user.id);
        setSelectedAuction(detail);
      }
      setError("");
    } catch (issue) {
      setError(issue.message);
    }
  }, [selectedAuction?.id, user]);

  useEffect(() => {
    api("/demo-users", null).then(setUsers).catch((issue) => setError(issue.message));
  }, []);

  useEffect(() => {
    if (!user) return;
    loadAuctions();
    const timer = window.setInterval(loadAuctions, 5000);
    return () => window.clearInterval(timer);
  }, [loadAuctions, user]);

  async function openAuction(auction) {
    try {
      setSelectedAuction(await api(`/auctions/${auction.id}`, user.id));
      setError("");
    } catch (issue) {
      setError(issue.message);
    }
  }

  async function createAuction(event) {
    event.preventDefault();
    const formElement = event.currentTarget;
    const form = new FormData(formElement);
    const selectedSuppliers = form.getAll("suppliers").map(Number);
    const triggers = form.getAll("triggers");
    try {
      const created = await api("/rfqs", user.id, {
        method: "POST",
        body: JSON.stringify({
          reference: form.get("reference"),
          name: form.get("name"),
          service_date: new Date(form.get("service_date")).toISOString(),
          starts_at: new Date(form.get("starts_at")).toISOString(),
          close_at: new Date(form.get("close_at")).toISOString(),
          forced_close_at: new Date(form.get("forced_close_at")).toISOString(),
          currency: form.get("currency"),
          trigger_window_minutes: Number(form.get("trigger_window_minutes")),
          extension_minutes: Number(form.get("extension_minutes")),
          triggers,
          supplier_organization_ids: selectedSuppliers,
        }),
      });
      setSelectedAuction(created);
      setNotice("RFQ auction created and suppliers invited.");
      formElement.reset();
      await loadAuctions();
    } catch (issue) {
      setError(issue.message);
    }
  }

  async function submitBid(event) {
    event.preventDefault();
    const formElement = event.currentTarget;
    const form = new FormData(formElement);
    try {
      await api(`/auctions/${selectedAuction.id}/bids`, user.id, {
        method: "POST",
        body: JSON.stringify({
          freight: Number(form.get("freight")),
          origin: Number(form.get("origin")),
          destination: Number(form.get("destination")),
          transit_days: Number(form.get("transit_days")),
          valid_until: new Date(form.get("valid_until")).toISOString(),
        }),
      });
      setNotice("Your quote has been submitted.");
      formElement.reset();
      await loadAuctions();
    } catch (issue) {
      setError(issue.message);
    }
  }

  if (!user) {
    return (
      <main className="welcome">
        <section className="welcome-card">
          <div className="brand"><span className="brand-symbol">G</span> RFQ Auction</div>
          <p className="eyebrow">BRITISH AUCTION DEMO</p>
          <h1>Choose a user to continue</h1>
          <p className="subheading">Switch between buyer and supplier views to try the auction flow.</p>
          {error && <p className="error">{error}</p>}
          <div className="user-options">
            {users.map((item) => (
              <button className="user-option" key={item.id} onClick={() => setUser(item)}>
                <span className="user-initial">{item.name[0]}</span>
                <span><strong>{item.name}</strong><small>{item.organization_name} · {item.role}</small></span>
                <span className="arrow">→</span>
              </button>
            ))}
          </div>
          <p className="demo-note">Simple demo user switcher — not production authentication.</p>
        </section>
      </main>
    );
  }

  return (
    <main className="page">
      <header className="topbar">
        <div className="brand"><span className="brand-symbol">G</span> RFQ Auction</div>
        <div className="topbar-user">
          <span>{user.organization_name}</span>
          <select aria-label="Switch demo user" value={user.id} onChange={(event) => {
            setUser(users.find((item) => item.id === Number(event.target.value)));
            setSelectedAuction(null);
          }}>
            {users.map((item) => <option value={item.id} key={item.id}>{item.name} ({item.role})</option>)}
          </select>
        </div>
      </header>

      <div className="content">
        {error && <div className="message error">{error}<button onClick={() => setError("")}>×</button></div>}
        {notice && <div className="message success">{notice}<button onClick={() => setNotice("")}>×</button></div>}

        {selectedAuction ? (
          <AuctionDetails
            auction={selectedAuction}
            buyer={isBuyer}
            onBack={() => setSelectedAuction(null)}
            onSubmitBid={submitBid}
          />
        ) : (
          <>
            <section className="page-title">
              <div>
                <p className="eyebrow">{isBuyer ? "BUYER VIEW" : "SUPPLIER VIEW"}</p>
                <h1>{isBuyer ? "RFQs and auctions" : "Invited auctions"}</h1>
                <p className="subheading">{isBuyer ? "Create an RFQ and follow supplier quotes." : "Review an invitation and submit a quote."}</p>
              </div>
            </section>

            {isBuyer && (
              <section className="panel create-panel">
                <div className="panel-title"><span className="step">1</span><div><h2>Create an RFQ auction</h2><p>Set the schedule, extension rules, and invited suppliers.</p></div></div>
                <form className="create-form" onSubmit={createAuction}>
                  <label>RFQ reference<input name="reference" placeholder="RFQ-001" required /></label>
                  <label>RFQ name<input name="name" placeholder="Freight service name" required /></label>
                  <label>Currency<select name="currency"><option>USD</option><option>INR</option><option>EUR</option><option>GBP</option></select></label>
                  <label>Pickup / service date<input name="service_date" type="datetime-local" required /></label>
                  <label>Bid start<input name="starts_at" type="datetime-local" required /></label>
                  <label>Bid close<input name="close_at" type="datetime-local" required /></label>
                  <label>Forced bid close<input name="forced_close_at" type="datetime-local" required /></label>
                  <label>Trigger window (X minutes)<input name="trigger_window_minutes" type="number" min="1" defaultValue="10" required /></label>
                  <label>Extension (Y minutes)<input name="extension_minutes" type="number" min="1" defaultValue="5" required /></label>
                  <fieldset>
                    <legend>Extend auction when</legend>
                    {TRIGGERS.map(([value, label]) => (
                      <label className="check-option" key={value}><input name="triggers" type="checkbox" value={value} defaultChecked />{label}</label>
                    ))}
                  </fieldset>
                  <fieldset>
                    <legend>Invite suppliers</legend>
                    {users.filter((item) => item.role === "supplier").map((supplier) => (
                      <label className="check-option" key={supplier.organization_id}>
                        <input name="suppliers" type="checkbox" value={supplier.organization_id} />
                        {supplier.organization_name}
                      </label>
                    ))}
                  </fieldset>
                  <button className="button" type="submit">Create RFQ auction</button>
                </form>
              </section>
            )}

            <section className="panel">
              <div className="panel-title"><span className="step">{isBuyer ? "2" : "1"}</span><div><h2>{isBuyer ? "Auction list" : "Your invitations"}</h2><p>Select an auction to see the details and activity.</p></div></div>
              {auctions.length ? (
                <div className="table-wrap">
                  <table>
                    <thead><tr><th>RFQ</th><th>Status</th>{isBuyer && <th>Lowest bid</th>}<th>Bid close</th><th>Forced close</th><th>Historical submissions</th></tr></thead>
                    <tbody>{auctions.map((auction) => (
                      <tr key={auction.id} onClick={() => openAuction(auction)}>
                        <td><strong>{auction.name}</strong><small>{auction.reference}</small></td>
                        <td><span className={`status ${auction.status}`}>{auction.status.replace("_", " ")}</span></td>
                        {isBuyer && <td>{money(auction.lowest_bid, auction.currency)}</td>}
                        <td>{formatDate(auction.close_at)}</td>
                        <td>{formatDate(auction.forced_close_at)}</td>
                        <td>{auction.bid_count}</td>
                      </tr>
                    ))}</tbody>
                  </table>
                </div>
              ) : <p className="empty">No auctions yet. Create one or switch to an invited supplier.</p>}
            </section>
          </>
        )}
      </div>
    </main>
  );
}

function AuctionDetails({ auction, buyer, onBack, onSubmitBid }) {
  const myBid = auction.bids?.find((bid) => bid.is_mine);
  const isOpen = auction.status === "active";
  const configNames = Object.fromEntries(TRIGGERS);

  return (
    <div className="details">
      <button className="back" onClick={onBack}>← Back to auctions</button>
      <section className="page-title detail-title">
        <div><p className="eyebrow">{auction.reference} · {auction.status.toUpperCase()}</p><h1>{auction.name}</h1><p className="subheading">Service date: {formatDate(auction.service_date)}</p></div>
      </section>
      {!isOpen && (
        <div className={`closed-banner ${auction.status === "force_closed" ? "forced" : ""}`}>
          <strong>{auction.status === "force_closed" ? "Auction force-closed" : auction.status === "closed" ? "Auction closed" : "Auction not yet open"}</strong>
          <span>{auction.status === "force_closed"
            ? "The forced-close deadline has passed. No further bids are accepted."
            : auction.status === "closed"
              ? "The bid close time has passed. No further bids are accepted."
              : `Bidding starts at ${formatDate(auction.starts_at)}.`}</span>
        </div>
      )}

      <section className="summary-grid">
        <div className="summary-card"><small>{buyer ? "CURRENT LOWEST BID" : "YOUR CURRENT RANK"}</small><strong>{buyer ? money(auction.lowest_bid, auction.currency) : auction.my_rank ? `L${auction.my_rank}` : "No bid yet"}</strong></div>
        <div className="summary-card"><small>CURRENT BID CLOSE</small><strong>{formatDate(auction.close_at)}</strong></div>
        <div className="summary-card forced"><small>FORCED CLOSE (HARD STOP)</small><strong>{formatDate(auction.forced_close_at)}</strong></div>
      </section>

      <div className="detail-columns">
        <section className="panel">
          <div className="panel-title"><span className="step">A</span><div><h2>{buyer ? "Supplier bids" : "Current ranking"}</h2><p>{buyer ? "Quotes sorted by total price." : "Competitor identities and quote details are hidden."}</p></div></div>
          {auction.bids?.length ? (
            <div className="table-wrap">
              <table>
                <thead><tr><th>Current rank</th>{buyer && <th>Supplier</th>}{!buyer && <th>Supplier</th>}<th>Freight</th><th>Origin</th><th>Destination</th><th>Total</th><th>Transit</th><th>Valid until</th></tr></thead>
                <tbody>{auction.bids.map((bid) => (
                  <tr key={bid.id} className={bid.is_mine ? "my-bid-row" : ""}>
                    <td><span className={`rank ${bid.rank === 1 ? "rank-first" : ""}`}>L{bid.rank}{bid.rank === 1 && <span className="rank-star"> ★</span>}</span>{bid.is_mine && <span className="you-label">YOU</span>}</td>
                    <td>{buyer ? <>{bid.supplier_name}<small>Latest quote #{bid.sequence}</small></> : bid.is_mine ? "Your company" : "Supplier"}</td>
                    <td>{money(bid.freight, auction.currency)}</td><td>{money(bid.origin, auction.currency)}</td><td>{money(bid.destination, auction.currency)}</td><td><strong>{money(bid.total, auction.currency)}</strong></td><td>{bid.transit_days} days</td><td>{formatDate(bid.valid_until)}</td>
                  </tr>
                ))}</tbody>
              </table>
            </div>
          ) : <p className="empty">No quotes have been submitted.</p>}
        </section>

        <section className="panel history-panel">
          <div className="panel-title"><span className="step">H</span><div><h2>Quotation history</h2><p>Previous submissions are retained separately and are not given a current rank.</p></div></div>
          {auction.bid_history?.length ? (
            <div className="table-wrap">
              <table>
                <thead><tr><th>Quote</th>{buyer && <th>Supplier</th>}<th>Status</th><th>Freight</th><th>Origin</th><th>Destination</th><th>Total</th><th>Transit</th><th>Valid until</th><th>Submitted</th></tr></thead>
                <tbody>{auction.bid_history.map((bid) => (
                  <tr key={bid.id}>
                    <td>#{bid.sequence}</td>
                    {buyer && <td>{bid.supplier_name}</td>}
                    <td><span className={`history-status ${bid.is_current ? "current" : ""}`}>{bid.is_current ? "Current quote" : "Previous quote"}</span></td>
                    <td>{money(bid.freight, auction.currency)}</td><td>{money(bid.origin, auction.currency)}</td><td>{money(bid.destination, auction.currency)}</td><td>{money(bid.total, auction.currency)}</td><td>{bid.transit_days} days</td><td>{formatDate(bid.valid_until)}</td><td>{formatDate(bid.submitted_at)}</td>
                  </tr>
                ))}</tbody>
              </table>
            </div>
          ) : <p className="empty">No quotation history.</p>}
        </section>

        <section className="panel">
          <div className="panel-title"><span className="step">B</span><div><h2>Auction configuration</h2><p>Extension rules selected by the buyer.</p></div></div>
          <div className="config-row"><span>Trigger window</span><strong>{auction.trigger_window_minutes} minutes</strong></div>
          <div className="config-row"><span>Extension duration</span><strong>{auction.extension_minutes} minutes</strong></div>
          <div className="config-row"><span>Extension triggers</span><strong>{auction.triggers.map((trigger) => configNames[trigger]).join(", ")}</strong></div>
        </section>

        {!buyer && isOpen && (
          <section className="panel">
            <div className="panel-title"><span className="step">C</span><div><h2>Submit a quote</h2><p>Your revised total must be lower than your previous quote.</p></div></div>
            {myBid && <p className="own-bid">Your latest quote: <strong>{money(myBid.total, auction.currency)}</strong> · Rank L{myBid.rank}</p>}
            <form className="bid-form" onSubmit={onSubmitBid}>
              <label>Freight charges<input name="freight" type="number" min="0" step="0.01" required /></label>
              <label>Origin charges<input name="origin" type="number" min="0" step="0.01" defaultValue="0" required /></label>
              <label>Destination charges<input name="destination" type="number" min="0" step="0.01" defaultValue="0" required /></label>
              <label>Transit time (days)<input name="transit_days" type="number" min="0" required /></label>
              <label>Quote valid until<input name="valid_until" type="datetime-local" required /></label>
              <button className="button" type="submit">Submit quote</button>
            </form>
          </section>
        )}

        <section className="panel activity">
          <div className="panel-title"><span className="step">D</span><div><h2>Auction activity</h2><p>Bid submissions and time extensions.</p></div></div>
          {auction.events?.length ? <ul>{auction.events.map((event, index) => <li key={`${event.created_at}-${index}`}><span className="event-type">{event.type}</span><span>{event.description}</span><time>{formatDate(event.created_at)}</time></li>)}</ul> : <p className="empty">No activity yet.</p>}
        </section>
      </div>
    </div>
  );
}

export default App;
