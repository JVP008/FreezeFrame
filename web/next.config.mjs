// The Railway image serves the exported pages and the API on one origin.
export default process.env.NEXT_PUBLIC_HOSTED_DEMO === "1" ? { output: "export" } : {};
