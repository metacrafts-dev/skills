window.BOARD = window.BOARD || {};
window.BOARD.doc = window.BOARD.doc || {};
window.BOARD.doc["runbook-deploy"] = "# Deploy runbook\n\nFollow these steps on a quiet morning.\n\n```sh\nrm -rf build\nnpm run build\n```\n\nThe site is ready when the harbor page says the facts are fresh.\n\n| Step | Check |\n| --- | --- |\n| Build | No errors |\n| Copy | Page opens |\n";
