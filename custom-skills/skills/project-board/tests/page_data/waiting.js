window.BOARD = window.BOARD || {};
window.BOARD.waiting = [
  {
    "id": "q-harbor-hours",
    "kind": "decision",
    "ask": "Should the harbor desk open on Sunday?",
    "explain": "The harbor office has two ways to do this and the choice changes who waits at the gate for a few days.",
    "terms": {
      "desk": "The small front desk at the harbor office.",
      "berth": "A place where a boat can stop."
    },
    "options": [
      {
        "id": "A",
        "do": "Open the desk for four Sunday hours in July.",
        "gain": "Visitors can ask in person.",
        "cost": "Two staff work one extra morning each."
      },
      {
        "id": "B",
        "do": "Keep the desk closed and add a Sunday phone line.",
        "gain": "No office rent on Sunday.",
        "cost": "Visitors without a phone cannot ask."
      },
      {
        "id": "C",
        "do": "Ask the library to hold the Sunday desk.",
        "gain": "No new staff needed.",
        "cost": "Library rules may slow returns."
      }
    ],
    "steps": [],
    "pick": "A",
    "because": "The small change is easy to undo if the morning rush goes badly.",
    "adviceFrom": {
      "label": "Harbor guide",
      "url": "https://example.com/guide"
    },
    "undo": "easy",
    "blocks": [
      "Summer flyers",
      "Sunday roster"
    ],
    "about": [
      {
        "label": "Harbor plan",
        "url": "https://example.com/plan"
      }
    ],
    "asked": "2026-12-27T01:30:00+02:00",
    "source": {
      "label": "Harbor notes",
      "url": "https://example.com/notes"
    },
    "full": true,
    "missing": [],
    "old": false,
    "maybeAnswered": null
  },
  {
    "id": "q-send-lease",
    "kind": "action",
    "ask": "Send the signed lease to the harbor office",
    "explain": "This is ready and only the owner can send it from the office mailbox.",
    "terms": {
      "lease": "The yearly agreement for the desk.",
      "outbox": "The tray for mail that is ready to send."
    },
    "options": [],
    "steps": [
      "Open the mail folder.",
      "Send the lease to the office."
    ],
    "pick": null,
    "because": "The lease is signed and waits in the outbox.",
    "adviceFrom": null,
    "undo": null,
    "blocks": [
      "Desk move"
    ],
    "about": [],
    "asked": "2026-12-27T01:10:00+02:00",
    "source": {
      "label": "Harbor notes",
      "url": "https://example.com/notes"
    },
    "full": true,
    "missing": [],
    "old": false,
    "maybeAnswered": null
  },
  {
    "id": "q-sign-colour",
    "kind": "decision",
    "ask": "Choose the sign colour for the ferry gate",
    "explain": "The ferry gate sign has faded and two colours fit the harbor look. Both are easy to paint over.",
    "terms": {
      "gate": "The main entrance to the ferry pier."
    },
    "options": [
      {
        "id": "A",
        "do": "Try the small change first.",
        "gain": "Little work and quick feedback.",
        "cost": "Only one desk sees the change."
      },
      {
        "id": "B",
        "do": "Change both desks at once.",
        "gain": "Everyone gets the same answer.",
        "cost": "A full morning of training."
      }
    ],
    "steps": [],
    "pick": "A",
    "because": "The small change is easy to undo if the morning rush goes badly.",
    "adviceFrom": {
      "label": "Harbor guide",
      "url": "https://example.com/guide"
    },
    "undo": "easy",
    "blocks": [
      "Summer flyers"
    ],
    "about": [
      {
        "label": "Harbor plan",
        "url": "https://example.com/plan"
      }
    ],
    "asked": "2026-12-25T09:00:00+02:00",
    "source": {
      "label": "Harbor notes",
      "url": "https://example.com/notes"
    },
    "full": true,
    "missing": [],
    "old": true,
    "maybeAnswered": null
  },
  {
    "id": "q-repaint-window",
    "kind": "decision",
    "ask": "Repaint the ticket window",
    "explain": "The ticket window paint is chipped near the handle. A closed ticket says the work may be finished.",
    "terms": {
      "gate": "The main entrance to the harbor yard."
    },
    "options": [
      {
        "id": "A",
        "do": "Try the small change first.",
        "gain": "Little work and quick feedback.",
        "cost": "Only one desk sees the change."
      },
      {
        "id": "B",
        "do": "Change both desks at once.",
        "gain": "Everyone gets the same answer.",
        "cost": "A full morning of training."
      }
    ],
    "steps": [],
    "pick": "A",
    "because": "The small change is easy to undo if the morning rush goes badly.",
    "adviceFrom": {
      "label": "Harbor guide",
      "url": "https://example.com/guide"
    },
    "undo": "easy",
    "blocks": [
      "Summer flyers"
    ],
    "about": [
      {
        "label": "Harbor plan",
        "url": "https://example.com/plan"
      }
    ],
    "asked": "2026-12-25T12:00:00+02:00",
    "source": {
      "label": "Harbor notes",
      "url": "https://example.com/notes"
    },
    "full": true,
    "missing": [],
    "old": false,
    "maybeAnswered": "The linked ticket was closed last week, so this may already be done."
  },
  {
    "id": "q-printer-upstairs",
    "kind": "decision",
    "ask": "هل ننقل طابعة الميناء إلى الطابق العلوي؟",
    "explain": "The printer sits in the cold hall and the office upstairs has a free table beside the window.",
    "terms": {
      "gate": "The main entrance to the harbor yard."
    },
    "options": [
      {
        "id": "A",
        "do": "Try the small change first.",
        "gain": "Little work and quick feedback.",
        "cost": "Only one desk sees the change."
      },
      {
        "id": "B",
        "do": "Change both desks at once.",
        "gain": "Everyone gets the same answer.",
        "cost": "A full morning of training."
      }
    ],
    "steps": [],
    "pick": "A",
    "because": "The small change is easy to undo if the morning rush goes badly.",
    "adviceFrom": {
      "label": "Harbor guide",
      "url": "https://example.com/guide"
    },
    "undo": "easy",
    "blocks": [
      "Summer flyers"
    ],
    "about": [
      {
        "label": "Harbor plan",
        "url": "https://example.com/plan"
      }
    ],
    "asked": "2026-12-26T10:00:00+02:00",
    "source": {
      "label": "Harbor notes",
      "url": "https://example.com/notes"
    },
    "full": false,
    "missing": [
      "the undo cost is not written",
      "code HX12 is not explained"
    ],
    "old": false,
    "maybeAnswered": null
  },
  {
    "id": "q-locker-labels",
    "kind": "decision",
    "ask": "Use the new locker labels",
    "explain": "The new labels name each locker by row and number, which is easier to read than the old bird names.",
    "terms": {
      "row": "A line of lockers by the east wall."
    },
    "options": [
      {
        "id": "A",
        "do": "Try the small change first.",
        "gain": "Little work and quick feedback.",
        "cost": "Only one desk sees the change."
      },
      {
        "id": "B",
        "do": "Change both desks at once.",
        "gain": "Everyone gets the same answer.",
        "cost": "A full morning of training."
      }
    ],
    "steps": [],
    "pick": "A",
    "because": "The small change is easy to undo if the morning rush goes badly.",
    "adviceFrom": {
      "label": "Harbor guide",
      "url": "https://example.com/guide"
    },
    "undo": "easy",
    "blocks": [
      "Summer flyers"
    ],
    "about": [
      {
        "label": "Harbor plan",
        "url": "https://example.com/plan"
      }
    ],
    "asked": "2026-12-27T01:30:00+02:00",
    "source": {
      "label": "Harbor notes",
      "url": "https://example.com/notes"
    },
    "full": true,
    "missing": [],
    "old": false,
    "maybeAnswered": null
  },
  {
    "id": "q-return-key",
    "kind": "action",
    "ask": "Return the spare gate key",
    "explain": "This is ready and only the owner can send it from the office mailbox.",
    "terms": {
      "key": "The brass key for the side gate.",
      "gate": "The main entrance to the harbor yard."
    },
    "options": [],
    "steps": [
      "Put the key in the brown envelope.",
      "Leave it at the harbor office desk."
    ],
    "pick": null,
    "because": "The night guard asked for it before the weekend.",
    "adviceFrom": null,
    "undo": null,
    "blocks": [
      "Desk move"
    ],
    "about": [],
    "asked": "2026-12-26T16:00:00+02:00",
    "source": {
      "label": "Harbor notes",
      "url": "https://example.com/notes"
    },
    "full": true,
    "missing": [],
    "old": false,
    "maybeAnswered": null
  },
  {
    "id": "q-long-terms",
    "kind": "decision",
    "ask": "Approve the full harbor wording list",
    "explain": "The harbor office has two ways to do this and the choice changes who waits at the gate for a few days.",
    "terms": {
      "harbor word 1": "A short meaning for harbor word 1.",
      "harbor word 2": "A short meaning for harbor word 2.",
      "harbor word 3": "A short meaning for harbor word 3.",
      "harbor word 4": "A short meaning for harbor word 4.",
      "harbor word 5": "A short meaning for harbor word 5.",
      "harbor word 6": "A short meaning for harbor word 6.",
      "harbor word 7": "A short meaning for harbor word 7.",
      "harbor word 8": "A short meaning for harbor word 8.",
      "harbor word 9": "A short meaning for harbor word 9.",
      "harbor word 10": "A short meaning for harbor word 10.",
      "harbor word 11": "A short meaning for harbor word 11.",
      "harbor word 12": "A short meaning for harbor word 12.",
      "harbor word 13": "A short meaning for harbor word 13.",
      "harbor word 14": "A short meaning for harbor word 14.",
      "harbor word 15": "A short meaning for harbor word 15.",
      "harbor word 16": "A short meaning for harbor word 16.",
      "harbor word 17": "A short meaning for harbor word 17.",
      "harbor word 18": "A short meaning for harbor word 18.",
      "harbor word 19": "A short meaning for harbor word 19.",
      "harbor word 20": "A short meaning for harbor word 20."
    },
    "options": [
      {
        "id": "A",
        "do": "Approve every word as written.",
        "gain": "The guide can go out today.",
        "cost": "Some words stay long."
      },
      {
        "id": "B",
        "do": "Approve only the first ten words.",
        "gain": "Short words are easier to read.",
        "cost": "The guide waits one more day."
      }
    ],
    "steps": [],
    "pick": "A",
    "because": "The small change is easy to undo if the morning rush goes badly.",
    "adviceFrom": {
      "label": "Harbor guide",
      "url": "https://example.com/guide"
    },
    "undo": "easy",
    "blocks": [
      "Summer flyers"
    ],
    "about": [
      {
        "label": "Harbor plan",
        "url": "https://example.com/plan"
      }
    ],
    "asked": null,
    "source": {
      "label": "Harbor notes",
      "url": "https://example.com/notes"
    },
    "full": true,
    "missing": [],
    "old": false,
    "maybeAnswered": null
  },
  {
    "id": "q-later-rota",
    "ask": "Change the winter rota to fewer mornings",
    "explain": "The rota can stay as it is for now and be changed when the season starts.",
    "terms": {},
    "options": [{"id":"A", "do":"Keep the winter rota as it is.", "gain":"No rota changes now.", "cost":"A busy morning stays busy."},{"id":"B", "do":"Cut one winter morning.", "gain":"Staff have a quieter week.", "cost":"One morning has less cover."}],
    "steps": [],
    "pick": "A",
    "because": "The current rota still works through the season.",
    "adviceFrom": {"label":"Harbor guide", "url":"https://example.com/guide"},
    "undo": "easy",
    "blocks": [],
    "about": [],
    "asked": "2026-12-26T08:00:00+02:00",
    "source": {"label":"Harbor notes", "url":"https://example.com/notes"},
    "full": true,
    "missing": [],
    "old": false,
    "maybeAnswered": null,
    "later": true
  },
  {
    "id": "q-later-paint",
    "ask": "Paint the back stairs next spring",
    "explain": "The back stairs can wait until the weather is dry and the front work is done.",
    "terms": {},
    "options": [{"id":"A", "do":"Wait until spring to paint them.", "gain":"The paint dries properly.", "cost":"The stairs look worn for now."},{"id":"B", "do":"Paint a small patch now.", "gain":"The worn step is covered.", "cost":"The paint may not last the winter."}],
    "steps": [],
    "pick": "A",
    "because": "Painting in the wet season wastes paint.",
    "adviceFrom": {"label":"Harbor guide", "url":"https://example.com/guide"},
    "undo": "easy",
    "blocks": [],
    "about": [],
    "asked": "2026-12-25T08:00:00+02:00",
    "source": {"label":"Harbor notes", "url":"https://example.com/notes"},
    "full": true,
    "missing": [],
    "old": false,
    "maybeAnswered": null,
    "later": true
  },
  {
    "id": "q-later-books",
    "ask": "Move the old ledgers to the storage room",
    "explain": "The ledgers are safe in the office cupboard and can move when the storage room is clear.",
    "terms": {},
    "options": [{"id":"A", "do":"Leave the ledgers where they are.", "gain":"No boxes are moved this month.", "cost":"The cupboard stays full."},{"id":"B", "do":"Move a few boxes each week.", "gain":"The cupboard empties slowly.", "cost":"The storage room needs space first."}],
    "steps": [],
    "pick": "A",
    "because": "The ledgers are not in anybody else's way yet.",
    "adviceFrom": {"label":"Harbor guide", "url":"https://example.com/guide"},
    "undo": "easy",
    "blocks": [],
    "about": [],
    "asked": "2026-12-24T08:00:00+02:00",
    "source": {"label":"Harbor notes", "url":"https://example.com/notes"},
    "full": true,
    "missing": [],
    "old": false,
    "maybeAnswered": null,
    "later": true
  }
];
