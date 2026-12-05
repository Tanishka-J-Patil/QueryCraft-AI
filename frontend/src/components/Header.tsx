interface HeaderProps {
  activePage: "trajectories" | "results" | "security";
}

const NAV_ITEMS = [
  { id: "trajectories", hash: "#trajectories", label: "Ask" },
  { id: "results", hash: "#results", label: "Results" },
  { id: "security", hash: "#security", label: "SQL safety" },
] as const;

export default function Header({ activePage }: HeaderProps) {
  return (
    <header className="bg-[#F7F4FC] text-[#2D2835] border-b border-[#E8E2F0]">
      <div className="max-w-7xl mx-auto px-4 sm:px-6 lg:px-8 py-5 flex flex-col items-center gap-3 text-center">
        <div>
          <div className="text-2xl sm:text-3xl font-semibold tracking-tight text-[#2D2835]">QueryCraft AI</div>
          <p className="mt-1 text-sm text-slate-600">Ask a database a question in plain English.</p>
        </div>

        <nav aria-label="Main navigation" className="flex items-center gap-1 rounded-full border border-[#E8E2F0] bg-white p-1">
          {NAV_ITEMS.map((item) => {
            const isActive = activePage === item.id;
            return (
              <a
                key={item.id}
                href={item.hash}
                className={`px-4 py-1.5 rounded-full text-sm font-medium transition-colors ${
                  isActive
                    ? "bg-[#716184] text-white"
                    : "text-slate-600 hover:text-[#493D5A] hover:bg-[#F3EFF8]"
                }`}
              >
                {item.label}
              </a>
            );
          })}
        </nav>
      </div>
    </header>
  );
}
