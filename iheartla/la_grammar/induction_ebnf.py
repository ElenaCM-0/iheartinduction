##!#HERE# Define the grammar of a proof by induction. This will be read by tatsu
INDUCTION = r"""
proof_declaration::Proof
    = 
    PROOF ':' ~ {hspace} ind:induction_declaration
    ;

# 'Induction(' over:(n | m) ')' {line}+
#     '\tStatement:' {hspace} te
induction_declaration::Induction
    =
    'Induction(n)' {separator_with_space}+
    'IH:' {separator_with_space}+ ih:ih {separator_with_space}+ 
    'Base:' {hspace} 'n=' basen:integer {separator_with_space}+ basep:chain_equality {separator_with_space}+
    'IS:' {hspace} 'n=>n+' step_size:integer {separator_with_space}+
    proof:chain_equality
    ;

ih::InductionHypothesis
    =
    eq:equality
    ;

chain_equality::ChainEquality
    =
    | lhs:chain_equality {hspace} '=' {hspace} rhs:expression
    | eq: equality
    ;

equality::Equality
    =
    lhs:expression {hspace} '=' {hspace} rhs:expression
    ;

induction_identifier::InductionIdentifier
    =
     '$' ('IH-' ihop:identifier_alone | var:identifier_alone)
    ;

# text_with_n::TextN
#     =
#     '$n' textAfter:/[a-zA-Z ]/
#     | textBefore:/[a-zA-Z ]/ '$n'
# 
"""