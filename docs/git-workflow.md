
# Git Workflow

## Overview

The project uses Git for version control and GitHub for remote
repository management.

A three-branch strategy is used to separate development,
testing, and stable releases.

## Branching Strategy

### Development Branch (dev)

The development branch is the primary working branch.

It is used for:

- Feature implementation
- Bug fixes
- Documentation
- Unit and integration test development
- Refactoring

Direct commits and pushes are allowed on this branch.

### Testing Branch (testing)

The testing branch is used for integration testing and
validation before changes are released to the main branch.

Changes are introduced through pull requests from dev.

If defects are identified during testing, they are fixed
on the development branch and submitted through a new
pull request.

### Main Branch (main)

The main branch contains stable and validated versions
of the project.

Changes are introduced through pull requests from testing
after successful validation.

Direct development on the main branch is not allowed.

## Development Workflow

1. Implement changes on the dev branch.
2. Commit changes with descriptive commit messages.
3. Push changes to the remote dev branch.
4. Create a pull request from dev to testing.
5. Review the changes and perform validation.
6. Merge the changes into testing.
7. Perform integration and acceptance testing.
8. Create a pull request from testing to main.
9. Merge the validated changes into main.

## Branch Protection

Branch protection rules are configured for testing and main.

The following restrictions are applied:

- Pull requests are required before merging.
- Direct pushes are restricted.
- Pull request conversations must be resolved.
- Administrators cannot bypass the configured rules.
- Force pushes are not allowed.
- Branch deletion is not allowed.

Mandatory external approvals are not required because
this is an individual academic project.

## Commit Strategy

Commits should be small, meaningful, and focused on a
specific task or change.

Commit messages should clearly describe the changes made.

Examples:

- Add mock vLLM service
- Implement health check monitoring
- Fix timeout handling
- Add unit tests for failure detection
- Document system architecture

## Automated Testing

Automated tests will be introduced during development.

Continuous integration and required status checks will
be configured when the testing infrastructure is available.

## Project Management

Trello is used to manage sprint planning, development tasks,
acceptance criteria, and project progress.

Tasks are considered complete when their acceptance criteria
are satisfied and the relevant implementation and
documentation have been verified.
