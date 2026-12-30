# ADR-0037: Add people without an email

- Status: Accepted. Adds to ADR-0008
- Date: 2026-12-30

## Context
Owners want to add their people themselves: some have no mailbox that they read, and a trial has no mail service.

## Decision
- "Add person" shows a **temporary password** once. The person signs in with it on the normal page, and has to choose their own before anything opens.
- It is an invitation with the token on the screen instead of in an email. **The account appears only when the person joins**, so nobody ever knows the password of a working account, and nothing works with a forgotten temporary one.
- 99 random bits, stored as a hash, works once with its address, 72 hours. A new one ends the old one, and the link of an email.
- Same right, roles, seats and trail as an invitation. The answer does not say whether the address has an account elsewhere. Whoever has one signs in with their own password to join.

## Consequences
- Whoever adds a person could use the temporary password themselves and act as two people, for example to approve their own order. With a second mailbox that was possible before. The activity log shows who made it, and the session of the other person shows from where it was used.
- So the address is not proven. A password reset by email proves it, and then removes a second factor that was set up before.

## Alternatives considered
The owner sets the password: then two people know it, and nobody can say who did what.
