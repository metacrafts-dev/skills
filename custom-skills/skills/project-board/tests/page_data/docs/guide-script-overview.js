window.BOARD = window.BOARD || {};
window.BOARD.doc = window.BOARD.doc || {};
window.BOARD.doc["guide-script-overview"] = "# Script overview\n\nThe small harbor script runs in this order.\n\n```mermaid\ngraph TD\n  A[Read record] --> B[Collect facts]\n  B --> C[Write page data]\n  C --> D[Open page]\n```\n\nIf the drawing cannot load, the page shows this source text instead.\n";
