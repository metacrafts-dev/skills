window.BOARD = window.BOARD || {};
window.BOARD.architecture = [
  {
    "id": "surface",
    "name": "What people use",
    "components": [
      {
        "id": "intake-desk",
        "name": "Intake desk",
        "what": "The desk window where the harbor day starts.",
        "inUse": false,
        "done": 4,
        "total": 4,
        "percent": 100,
        "parts": [
          "intake",
          "holds"
        ],
        "docs": [
          {
            "label": "intake.md",
            "url": "https://example.com/docs/intake.md"
          }
        ]
      },
      {
        "id": "renewal-line",
        "name": "Renewal line",
        "what": "The line that renews the covers.",
        "inUse": true,
        "done": 4,
        "total": 5,
        "percent": 80,
        "parts": [
          "renewals",
          "search-index"
        ],
        "docs": []
      },
      {
        "id": "phone-comp",
        "name": "Phone",
        "what": "The app on the phone of the staff.",
        "inUse": true,
        "done": 0,
        "total": 0,
        "percent": null,
        "parts": [
          "phone-offline"
        ],
        "docs": []
      },
      {
        "id": "members-comp",
        "name": "Members",
        "what": "The list of the members.",
        "inUse": false,
        "done": 0,
        "total": 2,
        "percent": 0,
        "parts": [
          "members"
        ],
        "docs": []
      }
    ]
  },
  {
    "id": "floor",
    "name": "What it runs on",
    "components": [
      {
        "id": "harbor-archive",
        "name": "Archive",
        "what": "The archive of the harbor.",
        "inUse": false,
        "done": 3,
        "total": 4,
        "percent": 75,
        "parts": [
          "archive",
          "covers"
        ],
        "docs": []
      },
      {
        "id": "desk-comp",
        "name": "Desk scan",
        "what": "The scanner at the front desk.",
        "inUse": false,
        "done": 2,
        "total": 2,
        "percent": 100,
        "parts": [
          "desk-scan"
        ],
        "docs": []
      },
      {
        "id": "fines-paper",
        "name": "ورق الغرامات",
        "what": "The paper list of the fines.",
        "inUse": false,
        "done": 0,
        "total": 0,
        "percent": null,
        "parts": [
          "reports-fines"
        ],
        "docs": []
      }
    ]
  }
];
