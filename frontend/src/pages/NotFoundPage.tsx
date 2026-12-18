import { Link } from "react-router-dom";

/** Shown for any address inside the app that isn't a page. (Unknown addresses typed into the browser get the
 * static 404.html from the server, with a real 404 status.) */
export default function NotFoundPage() {
  return (
    <div className="px-4 md:px-6 py-12 max-w-xl">
      <h1 className="text-3xl md:text-4xl mb-3">Page not found</h1>
      <p className="text-base-muted mb-6">This page doesn't exist or has moved.</p>
      <Link to="/overview" className="inline-block px-6 py-3 bg-accent-brand text-white font-bold">Go to the overview</Link>
    </div>
  );
}
