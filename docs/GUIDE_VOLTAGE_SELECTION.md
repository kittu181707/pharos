# Review unissued guide voltage choices

A guide specification is not an issued project value. Native **UFGS 26 13
00** page 9 prints a switchgear voltage choice beginning
`[15.5 kV][27 kV][38 kV][as`. The submittal check previously treated the
first option as an exact buyer requirement and returned `complies` for a
synthetic 15.5 kV supplier offer. **UFGS 26 11 13.00 20** page 51 has the
same ambiguity in an adjacent bracketed system-voltage list. The check now
leaves the value unset and requests the issued project rating, preserving the
same-page source quotation and original document hash.

Sources read from the existing public cache:

- [UFGS 26 13 00](https://www.wbdg.org/FFC/DOD/UFGS/UFGS%2026%2013%2000.pdf):
  `cb5301cb4f483fd06412a1174ca5d85c59d3a6fb0c411304fe1a37b1d8d1388b`.
- [UFGS 26 11 13.00 20](https://www.wbdg.org/FFC/DOD/UFGS/UFGS%2026%2011%2013.00%2020.pdf):
  `3845238c70227ba4ae7e81d535b7ed34dd506bd7a8a3be2d94990743e5e82610`.

Scope: adjacent visibly bracketed choices on one readable buyer line tied
to an explicit rated-, maximum-, system-voltage or voltage-rating label.
This also holds a numeric option paired with an explicit blank or
`as indicated` alternative. It does not select any option, fetch a project
drawing, treat a vendor model as buyer approval, or resolve arbitrary
cross-page clauses, non-voltage template fields, or component-versus-system
voltages. The PDFs are not changed or redistributed.
