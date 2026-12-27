window.BOARD = window.BOARD || {};
window.BOARD.parts = [
  {
    "id": "covers",
    "name": "Covers",
    "lane": "core",
    "after": [],
    "goal": "Keep covers clear and easy to check.",
    "state": "completed",
    "stateNote": null,
    "steps": [
      {
        "name": "Write down the rule",
        "state": "done",
        "counted": true
      },
      {
        "name": "Try it at one desk",
        "state": "done",
        "counted": false
      }
    ],
    "bug": {
      "what": "Renewal date showed the wrong month",
      "since": "2026-12-20T10:00:00+02:00",
      "label": "Issue 12",
      "url": "https://example.com/issues/12"
    },
    "conflict": null,
    "evidence": "Every cover has a renewal date.",
    "tests": "passed",
    "moved": "2026-12-26T23:00:00+02:00",
    "links": [
      {
        "label": "Notes",
        "url": "https://example.com/notes"
      }
    ]
  },
  {
    "id": "intake",
    "name": "Intake",
    "lane": "core",
    "after": [
      "covers"
    ],
    "goal": "Keep intake clear and easy to check.",
    "state": "completed",
    "stateNote": null,
    "steps": [
      {
        "name": "Write down the rule",
        "state": "done",
        "counted": true
      },
      {
        "name": "Try it at one desk",
        "state": "done",
        "counted": true
      }
    ],
    "bug": null,
    "conflict": null,
    "evidence": "The harbor log agrees with this.",
    "tests": "failed",
    "moved": "2026-12-26T20:30:00+02:00",
    "links": [
      {
        "label": "Notes",
        "url": "https://example.com/notes"
      }
    ]
  },
  {
    "id": "holds",
    "name": "Holds",
    "lane": "core",
    "after": [
      "intake"
    ],
    "goal": "Keep holds clear and easy to check.",
    "state": "released",
    "stateNote": "in version 1.2, live",
    "steps": [
      {
        "name": "Write down the rule",
        "state": "done",
        "counted": true
      },
      {
        "name": "Try it at one desk",
        "state": "done",
        "counted": true
      }
    ],
    "bug": null,
    "conflict": null,
    "evidence": "The harbor log agrees with this.",
    "tests": "unknown",
    "moved": "2026-12-26T19:00:00+02:00",
    "links": [
      {
        "label": "Notes",
        "url": "https://example.com/notes"
      }
    ]
  },
  {
    "id": "members",
    "name": "Members",
    "lane": "core",
    "after": [
      "holds"
    ],
    "goal": "Keep members clear and easy to check.",
    "state": "completed",
    "stateNote": "live, switched off",
    "steps": [
      {
        "name": "Write down the rule",
        "state": "done",
        "counted": false
      },
      {
        "name": "Try it at one desk",
        "state": "done",
        "counted": false
      }
    ],
    "bug": null,
    "conflict": null,
    "evidence": "The harbor log agrees with this.",
    "tests": null,
    "moved": "2026-12-26T16:00:00+02:00",
    "links": [
      {
        "label": "Notes",
        "url": "https://example.com/notes"
      }
    ]
  },
  {
    "id": "search-index",
    "name": "Search index",
    "lane": "core",
    "after": [
      "members"
    ],
    "goal": "Keep search index clear and easy to check.",
    "state": "in review",
    "stateNote": null,
    "steps": [
      {
        "name": "Write down the rule",
        "state": "done",
        "counted": true
      },
      {
        "name": "Try it at one desk",
        "state": "done",
        "counted": true
      }
    ],
    "bug": null,
    "conflict": null,
    "evidence": "A pull request waits for review.",
    "tests": null,
    "moved": "2026-12-27T01:45:00+02:00",
    "links": [
      {
        "label": "Notes",
        "url": "https://example.com/notes"
      }
    ]
  },
  {
    "id": "renewals",
    "name": "Renewals",
    "lane": "core",
    "after": [
      "search-index"
    ],
    "goal": "Keep renewals clear and easy to check.",
    "state": "building",
    "stateNote": null,
    "steps": [
      {
        "name": "Write down the rule",
        "state": "done",
        "counted": true
      },
      {
        "name": "Try it at one desk",
        "state": "done",
        "counted": true
      },
      {
        "name": "Connect the reminder job",
        "state": "now",
        "counted": false
      }
    ],
    "bug": null,
    "conflict": null,
    "evidence": "A branch is ahead of the main line.",
    "tests": null,
    "moved": "2026-12-27T01:50:00+02:00",
    "links": [
      {
        "label": "Notes",
        "url": "https://example.com/notes"
      }
    ]
  },
  {
    "id": "invoices",
    "name": "Invoices",
    "lane": "core",
    "after": [
      "renewals"
    ],
    "goal": "Keep invoices clear and easy to check.",
    "state": "planned",
    "stateNote": null,
    "steps": [
      {
        "name": "Write down the rule",
        "state": "done",
        "counted": true
      },
      {
        "name": "Try it at one desk",
        "state": "done",
        "counted": true
      }
    ],
    "bug": null,
    "conflict": null,
    "evidence": "The harbor log agrees with this.",
    "tests": null,
    "moved": "2026-12-26T12:00:00+02:00",
    "links": [
      {
        "label": "Notes",
        "url": "https://example.com/notes"
      }
    ]
  },
  {
    "id": "own-login",
    "name": "Own login",
    "lane": "core",
    "after": [
      "invoices"
    ],
    "goal": "Keep own login clear and easy to check.",
    "state": "planned",
    "stateNote": "in version 0.3.0, not live yet",
    "steps": [
      {
        "name": "Write down the rule",
        "state": "done",
        "counted": true
      },
      {
        "name": "Try it at one desk",
        "state": "done",
        "counted": true
      }
    ],
    "bug": null,
    "conflict": null,
    "evidence": "The harbor log agrees with this.",
    "tests": null,
    "moved": "2026-12-24T12:00:00+02:00",
    "links": [
      {
        "label": "Notes",
        "url": "https://example.com/notes"
      }
    ]
  },
  {
    "id": "notices",
    "name": "Notices",
    "lane": "core",
    "after": [
      "own-login"
    ],
    "goal": "Keep notices clear and easy to check.",
    "state": "planned",
    "stateNote": null,
    "steps": [
      {
        "name": "Write down the rule",
        "state": "done",
        "counted": true
      },
      {
        "name": "Try it at one desk",
        "state": "done",
        "counted": true
      }
    ],
    "bug": null,
    "conflict": null,
    "evidence": "The harbor log agrees with this.",
    "tests": null,
    "moved": "2026-12-23T12:00:00+02:00",
    "links": [
      {
        "label": "Notes",
        "url": "https://example.com/notes"
      }
    ]
  },
  {
    "id": "reports",
    "name": "Reports",
    "lane": "core",
    "after": [
      "notices"
    ],
    "goal": "Keep reports clear and easy to check.",
    "state": "planned",
    "stateNote": null,
    "steps": [
      {
        "name": "Write down the rule",
        "state": "done",
        "counted": true
      },
      {
        "name": "Try it at one desk",
        "state": "done",
        "counted": true
      }
    ],
    "bug": null,
    "conflict": null,
    "evidence": "The harbor log agrees with this.",
    "tests": null,
    "moved": "2026-12-22T12:00:00+02:00",
    "links": [
      {
        "label": "Notes",
        "url": "https://example.com/notes"
      }
    ]
  },
  {
    "id": "archive",
    "name": "الأرشيف",
    "lane": "core",
    "after": [
      "reports"
    ],
    "goal": "Keep archive clear and easy to check.",
    "state": "merged",
    "stateNote": "live, switched off",
    "steps": [
      {
        "name": "Write down the rule",
        "state": "done",
        "counted": true
      },
      {
        "name": "Try it at one desk",
        "state": "done",
        "counted": true
      }
    ],
    "bug": null,
    "conflict": null,
    "evidence": "The harbor log agrees with this.",
    "tests": null,
    "moved": "2026-12-21T12:00:00+02:00",
    "links": [
      {
        "label": "Notes",
        "url": "https://example.com/notes"
      }
    ]
  },
  {
    "id": "export",
    "name": "Export",
    "lane": "core",
    "after": [
      "archive"
    ],
    "goal": "Keep export clear and easy to check.",
    "state": "merged",
    "stateNote": "partly merged",
    "steps": [
      {
        "name": "Write down the rule",
        "state": "done",
        "counted": true
      },
      {
        "name": "Try it at one desk",
        "state": "done",
        "counted": true
      }
    ],
    "bug": null,
    "conflict": null,
    "evidence": "One pull request is merged and work is left.",
    "tests": null,
    "moved": "2026-12-27T00:45:00+02:00",
    "links": [
      {
        "label": "Notes",
        "url": "https://example.com/notes"
      }
    ]
  },
  {
    "id": "data-clean",
    "name": "Data clean",
    "lane": "data",
    "after": [
      "members"
    ],
    "goal": "Keep data clean clear and easy to check.",
    "state": "idea",
    "stateNote": null,
    "steps": [
      {
        "name": "Write down the rule",
        "state": "done",
        "counted": true
      },
      {
        "name": "Try it at one desk",
        "state": "done",
        "counted": true
      }
    ],
    "bug": null,
    "conflict": null,
    "evidence": "The harbor log agrees with this.",
    "tests": null,
    "moved": "2026-12-26T09:00:00+02:00",
    "links": [
      {
        "label": "Notes",
        "url": "https://example.com/notes"
      }
    ]
  },
  {
    "id": "data-import",
    "name": "Data import",
    "lane": "data",
    "after": [
      "archive"
    ],
    "goal": "Keep data import clear and easy to check.",
    "state": "idea",
    "stateNote": null,
    "steps": [
      {
        "name": "Write down the rule",
        "state": "done",
        "counted": true
      },
      {
        "name": "Try it at one desk",
        "state": "done",
        "counted": true
      }
    ],
    "bug": null,
    "conflict": null,
    "evidence": "The harbor log agrees with this.",
    "tests": null,
    "moved": "2026-12-24T09:00:00+02:00",
    "links": [
      {
        "label": "Notes",
        "url": "https://example.com/notes"
      }
    ]
  },
  {
    "id": "search-spell",
    "name": "Search spell",
    "lane": "search",
    "after": [
      "holds"
    ],
    "goal": "Keep search spell clear and easy to check.",
    "state": "planned",
    "stateNote": null,
    "steps": [
      {
        "name": "Write down the rule",
        "state": "done",
        "counted": true
      },
      {
        "name": "Try it at one desk",
        "state": "done",
        "counted": true
      }
    ],
    "bug": null,
    "conflict": null,
    "evidence": "The harbor log agrees with this.",
    "tests": null,
    "moved": "2026-12-26T10:00:00+02:00",
    "links": [
      {
        "label": "Notes",
        "url": "https://example.com/notes"
      }
    ]
  },
  {
    "id": "search-tips",
    "name": "Search tips",
    "lane": "search",
    "after": [
      "invoices"
    ],
    "goal": "Keep search tips clear and easy to check.",
    "state": "idea",
    "stateNote": null,
    "steps": [
      {
        "name": "Write down the rule",
        "state": "done",
        "counted": true
      },
      {
        "name": "Try it at one desk",
        "state": "done",
        "counted": true
      }
    ],
    "bug": null,
    "conflict": null,
    "evidence": "The harbor log agrees with this.",
    "tests": null,
    "moved": "2026-12-25T10:00:00+02:00",
    "links": [
      {
        "label": "Notes",
        "url": "https://example.com/notes"
      }
    ]
  },
  {
    "id": "phone-app",
    "name": "Phone app",
    "lane": "phone",
    "after": [
      "members"
    ],
    "goal": "Keep phone app clear and easy to check.",
    "state": "in review",
    "stateNote": null,
    "steps": [
      {
        "name": "Write down the rule",
        "state": "done",
        "counted": true
      },
      {
        "name": "Try it at one desk",
        "state": "done",
        "counted": true
      }
    ],
    "bug": {
      "what": "Calls drop on old phones",
      "since": "2026-12-24T11:00:00+02:00",
      "label": "Issue 18",
      "url": "https://example.com/issues/18"
    },
    "conflict": null,
    "evidence": "A pull request is open for review.",
    "tests": null,
    "moved": "2026-12-27T01:20:00+02:00",
    "links": [
      {
        "label": "Notes",
        "url": "https://example.com/notes"
      }
    ]
  },
  {
    "id": "phone-offline",
    "name": "Phone offline",
    "lane": "phone",
    "after": [
      "search-index"
    ],
    "goal": "Keep phone offline clear and easy to check.",
    "state": "researched",
    "stateNote": null,
    "steps": [
      {
        "name": "Write down the rule",
        "state": "next",
        "counted": null
      },
      {
        "name": "Try it at one desk",
        "state": "next",
        "counted": null
      }
    ],
    "bug": null,
    "conflict": null,
    "evidence": "The harbor log agrees with this.",
    "tests": null,
    "moved": "2026-12-26T11:00:00+02:00",
    "links": [
      {
        "label": "Notes",
        "url": "https://example.com/notes"
      }
    ]
  },
  {
    "id": "desk-list",
    "name": "Desk list",
    "lane": "desk",
    "after": [
      "members"
    ],
    "goal": "Keep desk list clear and easy to check.",
    "state": "planned",
    "stateNote": null,
    "steps": [
      {
        "name": "Write down the rule",
        "state": "done",
        "counted": true
      },
      {
        "name": "Try it at one desk",
        "state": "done",
        "counted": true
      }
    ],
    "bug": {
      "what": "The list skips the last row",
      "since": "2026-12-23T09:00:00+02:00",
      "label": "Issue 21",
      "url": "https://example.com/issues/21"
    },
    "conflict": null,
    "evidence": "The harbor log agrees with this.",
    "tests": null,
    "moved": "2026-12-26T08:00:00+02:00",
    "links": [
      {
        "label": "Notes",
        "url": "https://example.com/notes"
      }
    ]
  },
  {
    "id": "desk-scan",
    "name": "Desk scan",
    "lane": "desk",
    "after": [
      "desk-list"
    ],
    "goal": "Keep desk scan clear and easy to check.",
    "state": "idea",
    "stateNote": null,
    "steps": [
      {
        "name": "Write down the rule",
        "state": "done",
        "counted": true
      },
      {
        "name": "Try it at one desk",
        "state": "done",
        "counted": true
      },
      {
        "name": "Sketch the layout",
        "state": "next",
        "counted": null
      }
    ],
    "bug": null,
    "conflict": null,
    "evidence": "The harbor log agrees with this.",
    "tests": null,
    "moved": "2026-12-25T08:00:00+02:00",
    "links": [
      {
        "label": "Notes",
        "url": "https://example.com/notes"
      }
    ]
  },
  {
    "id": "notices-sms",
    "name": "SMS notices",
    "lane": "notices",
    "after": [
      "phone-app"
    ],
    "goal": "Keep sms notices clear and easy to check.",
    "state": "researched",
    "stateNote": null,
    "steps": [
      {
        "name": "Write down the rule",
        "state": "done",
        "counted": true
      },
      {
        "name": "Try it at one desk",
        "state": "done",
        "counted": true
      }
    ],
    "bug": null,
    "conflict": null,
    "evidence": "The harbor log agrees with this.",
    "tests": null,
    "moved": "2026-12-26T15:00:00+02:00",
    "links": [
      {
        "label": "Notes",
        "url": "https://example.com/notes"
      }
    ]
  },
  {
    "id": "reports-monthly",
    "name": "Monthly report",
    "lane": "reports",
    "after": [],
    "goal": "Keep monthly report clear and easy to check.",
    "state": "idea",
    "stateNote": null,
    "steps": [
      {
        "name": "Write down the rule",
        "state": "done",
        "counted": true
      },
      {
        "name": "Try it at one desk",
        "state": "done",
        "counted": true
      }
    ],
    "bug": null,
    "conflict": null,
    "evidence": "The harbor log agrees with this.",
    "tests": null,
    "moved": "2026-12-20T08:00:00+02:00",
    "links": [
      {
        "label": "Notes",
        "url": "https://example.com/notes"
      }
    ]
  },
  {
    "id": "reports-fines",
    "name": "Fines report",
    "lane": "reports",
    "after": [],
    "goal": "Keep fines report clear and easy to check.",
    "state": "idea",
    "stateNote": null,
    "steps": [],
    "bug": null,
    "conflict": null,
    "evidence": "The harbor log agrees with this.",
    "tests": null,
    "moved": "2026-12-19T08:00:00+02:00",
    "links": [
      {
        "label": "Notes",
        "url": "https://example.com/notes"
      }
    ]
  }
];
