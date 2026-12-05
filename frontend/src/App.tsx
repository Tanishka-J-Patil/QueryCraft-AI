import { useState, useEffect } from "react";
import Header from "./components/Header";
import { Trajectories } from "./pages/Trajectories";
import { Results } from "./pages/Results";
import { SecurityLab } from "./pages/SecurityLab";

type Page = "trajectories" | "results" | "security";

function getPageFromHash(hash: string): Page {
  if (hash === "#results" || hash === "#analytics") return "results";
  if (hash === "#security") return "security";
  return "trajectories";
}

export default function App() {
  const [page, setPage] = useState<Page>(() => getPageFromHash(window.location.hash));

  useEffect(() => {
    function onHashChange() {
      setPage(getPageFromHash(window.location.hash));
    }
    window.addEventListener("hashchange", onHashChange);
    return () => window.removeEventListener("hashchange", onHashChange);
  }, []);

  return (
    <div className="min-h-screen bg-[#F7F4FC] flex flex-col text-[#2D2835]">
      <Header activePage={page} />
      <main className="flex-1 max-w-7xl mx-auto w-full px-4 sm:px-6 lg:px-8 py-8">
        {page === "trajectories" && <Trajectories />}
        {page === "results" && <Results />}
        {page === "security" && <SecurityLab />}
      </main>
      <footer className="border-t border-[#E8E2F0] bg-[#F7F4FC] py-4 text-center text-xs text-slate-500">
        Questions and databases from{" "}
        <a
          href="https://yale-lily.github.io/spider"
          target="_blank"
          rel="noreferrer"
          className="text-[#66547F] underline underline-offset-2 hover:text-[#493D5A]"
        >
          Spider
        </a>{" "}
        (Yu et al., 2018), CC BY-SA 4.0. Results are this project's own measurements.
      </footer>
    </div>
  );
}
